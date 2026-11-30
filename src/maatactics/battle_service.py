"""Use cases for battle input and screenshot-backed observation."""

import asyncio
import io
import time
from collections.abc import Callable
from typing import Literal

from PIL import Image

from maatactics.domain import Operation, Session, Snapshot, TacticalAction, TacticsError, utc_now
from maatactics.observers.native import merge_native_observation
from maatactics.observers.pause import observe_pause
from maatactics.session_coordinator import GAME_CONTROL, PAUSE_CONTROL, TACTICAL, SessionCoordinator

STATE_TOOLS = {"get_battle_state", "get_deployable_operators", "get_deployed_operators"}
BATTLE_TOOLS = TACTICAL | GAME_CONTROL | STATE_TOOLS | {"set_stage", "get_screenshot"}
ACTION_KINDS: dict[str, Literal["deploy", "retreat", "skill"]] = {
    "deploy_operator": "deploy",
    "retreat_operator": "retreat",
    "use_skill": "skill",
}


class BattleUseCases:
    def __init__(
        self,
        coordinator: SessionCoordinator,
        *,
        capture_interval: float,
        rate: Callable[[str, int], None],
    ):
        self.coordinator = coordinator
        self.capture_interval = capture_interval
        self._rate = rate
        self._last_capture = 0.0

    async def call(self, session: Session, kind: str, args: dict) -> dict:
        if kind in STATE_TOOLS:
            return self._read_state(session, kind, args["epoch"])
        if kind == "get_screenshot":
            return await self._get_screenshot(session, args)

        coordinator = self.coordinator
        duplicate = coordinator.prepare_operation(session, kind, args)
        if duplicate:
            return duplicate
        if kind == "set_stage":
            return self._set_stage(session, kind, args)

        coordinator.require_input_guard(session)
        if kind not in PAUSE_CONTROL:
            coordinator.require_agent_stage(session)
        coordinator.require_snapshot(session, args["expected_snapshot_id"])
        if kind == "set_battle_speed":
            return self._set_speed(session, kind, args)
        if kind in GAME_CONTROL:
            return self._control_pause(session, kind, args)
        return self._execute_tactical(session, kind, args)

    def _read_state(self, session: Session, kind: str, epoch: int) -> dict:
        self.coordinator.require_epoch(session, epoch)
        self._rate("state", 10)
        state = self.state(session)
        if kind == "get_battle_state":
            return state
        field = (
            "deployable_operators" if kind == "get_deployable_operators" else "deployed_operators"
        )
        return {
            "schema_version": "1.0",
            "session_id": session.session_id,
            "epoch": session.epoch,
            "snapshot": state["snapshot"],
            "operators": state["fields"][field],
            "warnings": state["warnings"],
        }

    async def _get_screenshot(self, session: Session, args: dict) -> dict:
        coordinator = self.coordinator
        coordinator.require_epoch(session, args["epoch"])
        self._rate("screenshot", 2)
        current = coordinator.frames.get(session.latest_snapshot_id)
        if (
            args.get("max_age_ms", 0)
            and current
            and current.public()["age_ms"] <= args["max_age_ms"]
        ):
            return current.public()
        return (await coordinator.read_snapshot(session, self.capture)).public()

    def snapshot_resource(self, session: Session, snapshot_id: str) -> Snapshot:
        frame = self.coordinator.frames.get(snapshot_id)
        if not frame or frame.session_id != session.session_id:
            raise TacticsError("RESOURCE_EXPIRED", "Screenshot is unknown or has expired")
        return frame

    def _set_stage(self, session: Session, kind: str, args: dict) -> dict:
        coordinator = self.coordinator

        async def bind_stage(operation: Operation) -> dict:
            stage = await coordinator.backend(session).set_stage(args["stage_name"])
            coordinator.bind_stage(session, stage)
            return {"epoch": session.epoch, "stage": stage}

        return coordinator.schedule(session, kind, args, 2000, bind_stage)

    def _set_speed(self, session: Session, kind: str, args: dict) -> dict:
        coordinator = self.coordinator
        if "absolute_speed" not in session.runtime_fingerprint.get("battle_features", []):
            raise TacticsError(
                "CAPABILITY_UNSUPPORTED", "Runtime has no verified absolute-speed control"
            )
        desired_speed = args["speed"]

        async def control_speed(operation: Operation) -> dict:
            before = await self.capture(session)
            operation.before_snapshot_id = before.snapshot_id
            current = before.vision.get("battle_speed")
            if before.battle_input_state == "unknown" or current not in (1, 2):
                raise TacticsError(
                    "BATTLE_STATE_UNKNOWN",
                    "Battle speed could not be recognized; no toggle issued",
                )
            issued = current != desired_speed
            result = {"input_execution": "not_required"}
            if issued:
                result = await coordinator.backend(session).toggle_battle_speed(desired_speed)
                issued = result.get("input_issued", True)
            for _ in range(3):
                after = await self.capture_after_input(session, issued=issued)
                operation.after_snapshot_id = after.snapshot_id
                if (
                    after.battle_input_state != "unknown"
                    and after.vision.get("battle_speed") == desired_speed
                ):
                    return {
                        **result,
                        "game_effect": "verified",
                        "battle_speed": desired_speed,
                        "input_issued": issued,
                        "verification_source": "vision",
                    }
            raise TacticsError(
                "VERIFICATION_FAILED",
                "Speed target was not observed after one toggle",
                effect_may_have_occurred=issued,
            )

        return coordinator.schedule(
            session, kind, args, args.get("timeout_ms", 10000), control_speed
        )

    def _control_pause(self, session: Session, kind: str, args: dict) -> dict:
        coordinator = self.coordinator
        desired = (
            "paused"
            if kind == "pause_battle"
            or (kind == "start_battle" and args.get("pause_at_start", True))
            else "running"
        )

        async def control_pause(operation: Operation) -> dict:
            before = await self.capture(session)
            operation.before_snapshot_id = before.snapshot_id
            observed = before.battle_input_state
            startup = {}
            startup_issued = False
            if kind in PAUSE_CONTROL and observed == "unknown":
                for _ in range(3):
                    before = await self.capture(session)
                    observed = before.battle_input_state
                    if observed != "unknown":
                        break
            if kind == "start_battle" and observed == "unknown":
                if (
                    before.vision.get("exercise_formation") is not True
                    or before.pause_observation["state"] != "unknown"
                ):
                    raise TacticsError(
                        "BATTLE_START_PRECONDITION", "A verified exercise formation is required"
                    )
                startup_issued = True
                startup = await coordinator.backend(session).start_battle()
                # A new battle cannot inherit units or observations from the last one.
                coordinator.bind_stage(session, session.stage, executing=True)
                for _ in range(12):
                    before = await self.capture_after_input(session)
                    operation.after_snapshot_id = before.snapshot_id
                    observed = before.battle_input_state
                    if observed != "unknown":
                        break
            if observed == "unknown":
                raise TacticsError(
                    "BATTLE_STATE_UNKNOWN",
                    "Battle pause state cannot be verified; no pause toggle was issued",
                    effect_may_have_occurred=startup_issued,
                )
            issued = observed != desired
            result = {"input_execution": "unknown" if startup_issued else "not_required"}
            if issued:
                try:
                    result = await coordinator.backend(session).toggle_battle_pause(observed)
                except TacticsError as error:
                    if startup_issued:
                        error.effect_may_have_occurred = True
                    raise
            after = before
            for _ in range(3):
                after = await self.capture_after_input(session, issued=issued or startup_issued)
                operation.after_snapshot_id = after.snapshot_id
                if after.battle_input_state == desired:
                    return {
                        **startup,
                        **result,
                        "game_effect": "verified",
                        "game_paused": desired == "paused",
                        "input_issued": issued or startup_issued,
                        "pause_click_issued": issued,
                        "start_issued": startup_issued,
                        "epoch": session.epoch,
                        "verification_source": "vision",
                        "pause_observation": after.pause_observation,
                    }
            raise TacticsError(
                "VERIFICATION_FAILED",
                "Pause target state was not observed after one click",
                effect_may_have_occurred=issued or startup_issued,
            )

        return coordinator.schedule(
            session,
            kind,
            args,
            args.get("timeout_ms", 60000 if kind == "start_battle" else 10000),
            control_pause,
        )

    def _execute_tactical(self, session: Session, kind: str, args: dict) -> dict:
        coordinator = self.coordinator
        if "location" in args:
            x, y = args["location"]
            if x >= session.stage["width"] or y >= session.stage["height"]:
                raise TacticsError("INVALID_LOCATION", "Location is outside the stage grid")
            location = (x, y)
        else:
            if session.runtime_fingerprint.get("battle_abi_version") != 1:
                raise TacticsError(
                    "CAPABILITY_UNSUPPORTED", "Named targets require persistent native context"
                )
            location = None
        action = TacticalAction(
            ACTION_KINDS[kind],
            name=args.get("name"),
            location=location,
            direction=args.get("direction") if kind == "deploy_operator" else None,
        )

        async def execute(operation: Operation) -> dict:
            before = await self.capture(session)
            operation.before_snapshot_id = before.snapshot_id
            if before.battle_input_state == "unknown":
                for _ in range(3):
                    before = await self.capture(session)
                    if before.battle_input_state != "unknown":
                        break
            if before.battle_input_state == "paused":
                raise TacticsError(
                    "BATTLE_PAUSED",
                    "Resume the battle through MCP before a standard tactical action",
                )
            if before.battle_input_state != "running":
                raise TacticsError(
                    "BATTLE_STATE_UNKNOWN",
                    "A running battle HUD is required; no tactical input issued",
                )
            result = await coordinator.backend(session).execute(action)
            operation.after_snapshot_id = (await self.capture_after_input(session)).snapshot_id
            session.intent_log.append(
                {
                    "operation_id": operation.operation_id,
                    "action": action.intent(),
                    "source": "intent_log",
                    "game_effect": "unknown",
                }
            )
            operation.warnings.append(
                "Task completion does not prove input delivery or game effect."
            )
            return result

        return coordinator.schedule(session, kind, args, args.get("timeout_ms", 10000), execute)

    async def capture_after_input(self, session: Session, *, issued: bool = True) -> Snapshot:
        try:
            return await self.capture(session)
        except TacticsError as error:
            if issued:
                error.effect_may_have_occurred = True
            raise
        except Exception as error:
            if not issued:
                raise
            raise TacticsError(
                "VERIFICATION_FAILED",
                "Could not observe the game after sending input",
                effect_may_have_occurred=True,
            ) from error

    async def capture(self, session: Session) -> Snapshot:
        await asyncio.sleep(max(0, self.capture_interval - (time.monotonic() - self._last_capture)))
        started = utc_now()
        png = await self.coordinator.backend(session).capture()
        self._last_capture = time.monotonic()
        capture_completed = utc_now()
        captured_monotonic = time.monotonic()
        if len(png) > 8 * 1024 * 1024:
            raise TacticsError("RESOURCE_TOO_LARGE", "Screenshot exceeds 8 MiB")
        with Image.open(io.BytesIO(png)) as image:
            if image.format != "PNG" or image.width * image.height > 16_777_216:
                raise TacticsError("INVALID_IMAGE", "Expected a bounded PNG screenshot")
            width, height = image.size
            image.verify()
        frame = Snapshot(
            session.session_id,
            session.epoch,
            png,
            width,
            height,
            started,
            capture_completed,
            captured_monotonic=captured_monotonic,
        )
        frame.pause_observation = observe_pause(png)
        if session.runtime_fingerprint.get("battle_abi_version") == 1 or (
            session.runtime_fingerprint.get("input_guard_version") == 1
        ):
            try:
                frame.native_observation = await self.coordinator.backend(session).observe(png)
            except TacticsError as error:
                if error.code not in {
                    "OBSERVER_FAILED",
                    "INVALID_IMAGE",
                    "UNSUPPORTED_IMAGE_GEOMETRY",
                }:
                    raise
                frame.native_observation_error = error.to_dict()
        frame.analysis_completed_at = utc_now()
        self.coordinator.record_snapshot(session, frame)
        return frame

    def state(self, session: Session) -> dict:
        frame = self.coordinator.frames.get(session.latest_snapshot_id)
        unknown = {
            "value": None,
            "status": "unsupported",
            "source": "vision",
            "observed_at": None,
            "confidence": None,
            "evidence_snapshot_id": None,
        }
        result = {
            "schema_version": "1.0",
            "session_id": session.session_id,
            "epoch": session.epoch,
            "snapshot": frame.public() if frame else None,
            "stage": session.stage,
            "fields": {
                name: dict(unknown)
                for name in (
                    "cost",
                    "kills",
                    "total_kills",
                    "deployable_operators",
                    "deployed_operators",
                    "skill_states",
                    "game_phase",
                    "battle_speed",
                )
            },
            "intent_log": list(session.intent_log),
            "warnings": ["Intent history is not a visually confirmed deployment list."],
        }
        if frame:
            merge_native_observation(result, frame)
            state = frame.pause_observation.get("state", "unknown")
            pause_stale = frame.public()["age_ms"] > 5000
            result["fields"]["paused"] = {
                "value": None if state == "unknown" or pause_stale else state == "paused",
                "status": "stale" if pause_stale else "unknown" if state == "unknown" else "known",
                "source": "vision",
                "confidence": None,
                "observed_at": frame.capture_completed_at,
                "evidence_snapshot_id": frame.snapshot_id,
            }
        return result
