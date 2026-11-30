"""Application service over device, session, battle, and Copilot use cases."""

import asyncio
import io
import json
import time
from collections import defaultdict, deque
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from PIL import Image

from maatactics.backends.maacore.params import tactical_action
from maatactics.copilot import (
    CopilotDocument,
    check_action_tiles,
    check_minimum_version,
    initial_progress,
    prepare_document,
    record_progress,
)
from maatactics.device_service import DeviceUseCases
from maatactics.domain import Operation, Session, Snapshot, TacticsError, utc_now
from maatactics.hybrid import HybridRun
from maatactics.hybrid_service import HybridSupport
from maatactics.observers.native import merge_native_observation
from maatactics.observers.pause import observe_pause
from maatactics.ports import BattleBackend
from maatactics.roster import RosterStore
from maatactics.roster_service import get_operator_roster, scan_operator_roster
from maatactics.session_coordinator import GAME_CONTROL, PAUSE_CONTROL, TACTICAL, SessionCoordinator


class TacticsService(HybridSupport):
    def __init__(
        self,
        backend_factory: Callable[[], BattleBackend],
        profiles: dict[str, dict[str, Any]],
        *,
        capture_interval: float = 0.5,
        limits_enabled: bool = True,
        data_root: Path | None = None,
    ):
        self.capture_interval = capture_interval
        self.limits_enabled = limits_enabled
        self.coordinator = SessionCoordinator()
        self.devices = DeviceUseCases(
            self.coordinator, backend_factory, profiles, roster_enabled=data_root is not None
        )
        self.copilots: dict[str, dict[str, tuple[CopilotDocument, dict]]] = defaultdict(dict)
        self._last_capture = 0.0
        self._rates: dict[str, deque] = defaultdict(deque)
        self.rosters = RosterStore(data_root) if data_root is not None else None

    @property
    def current_session_id(self) -> str | None:
        return self.coordinator.current_session_id

    @property
    def sessions(self) -> dict[str, Session]:
        return self.coordinator.sessions

    @property
    def backends(self) -> dict[str, BattleBackend]:
        return self.coordinator.backends

    @property
    def frames(self) -> dict[str, Snapshot]:
        return self.coordinator.frames

    @property
    def tasks(self) -> dict[str, asyncio.Task]:
        return self.coordinator.tasks

    @property
    def hybrid_runs(self) -> dict[str, HybridRun]:
        return self.coordinator.hybrid_runs

    def _rate(self, key: str, maximum: int) -> None:
        if not self.limits_enabled:
            return
        now = time.monotonic()
        history = self._rates[key]
        while history and history[0] <= now - 1:
            history.popleft()
        if len(history) >= maximum:
            raise TacticsError(
                "RATE_LIMITED", f"At most {maximum} {key} requests per second", retryable=True
            )
        history.append(now)

    async def call(self, kind: str, args: dict[str, Any]) -> dict[str, Any]:
        coordinator = self.coordinator
        coordinator.require_open()
        self._prune()
        if kind in {"pause_copilot", "revise_copilot", "resume_copilot"}:
            return await self._hybrid_tool(kind, args)
        if kind in {"connect_device", "start_game"}:
            return self.devices.connect_or_start(kind, args)
        if kind == "get_session_status":
            self._rate("status", 10)
            sid = args.get("session_id", self.current_session_id)
            return (
                coordinator.get_session(sid).public()
                if sid
                else {"schema_version": "1.0", "status": "no_session"}
            )
        if kind == "get_operator_roster":
            return get_operator_roster(self.rosters, args["account_key"])
        session = coordinator.get_session(args["session_id"])
        if kind == "get_operation":
            self._rate("operation", 5)
            return coordinator.get_operation(session, args["operation_id"]).public()
        if kind == "get_copilot_progress":
            self._rate("copilot_progress", 5)
            operation = coordinator.get_operation(session, args["run_id"])
            if operation.kind != "start_copilot":
                raise TacticsError("OPERATION_NOT_FOUND", "run_id is not a Copilot run")
            hybrid = coordinator.hybrid_runs.get(session.session_id)
            if hybrid and hybrid.run_id == operation.operation_id:
                if hybrid.active:
                    state = await coordinator.backend(session).hybrid_state()
                    if hybrid.active:
                        hybrid.state = state
                operation.result["hybrid"] = hybrid.state
            return {
                **operation.public(),
                "run_id": operation.operation_id,
                "progress": operation.result.get("progress", initial_progress()),
            }
        if kind == "cancel_operation":
            return coordinator.cancel(session, args["operation_id"])
        if kind == "stop_operations":
            return coordinator.stop(session)
        if kind == "disconnect_device":
            return coordinator.disconnect(session)
        if kind in {"get_battle_state", "get_deployable_operators", "get_deployed_operators"}:
            coordinator.require_epoch(session, args["epoch"])
            self._rate("state", 10)
            state = self.battle_state(session)
            if kind == "get_battle_state":
                return state
            field = (
                "deployable_operators"
                if kind == "get_deployable_operators"
                else "deployed_operators"
            )
            return {
                "schema_version": "1.0",
                "session_id": session.session_id,
                "epoch": session.epoch,
                "snapshot": state["snapshot"],
                "operators": state["fields"][field],
                "warnings": state["warnings"],
            }
        if kind == "get_screenshot":
            coordinator.require_epoch(session, args["epoch"])
            self._rate("screenshot", 2)
            current = self.frames.get(session.latest_snapshot_id)
            if (
                args.get("max_age_ms", 0)
                and current
                and current.public()["age_ms"] <= args["max_age_ms"]
            ):
                return current.public()
            return (await coordinator.read_snapshot(session, self._capture)).public()
        if kind not in TACTICAL | GAME_CONTROL | {
            "set_stage",
            "load_copilot",
            "start_copilot",
            "scan_operator_roster",
        }:
            raise TacticsError("CAPABILITY_UNSUPPORTED", f"Unsupported tool: {kind}")
        duplicate = coordinator.find_duplicate(session, kind, args)
        if duplicate:
            return duplicate
        coordinator.require_epoch(session, args["epoch"])
        coordinator.require_idle(session)
        hybrid = coordinator.hybrid_runs.get(session.session_id)
        if hybrid and hybrid.active and kind not in TACTICAL | PAUSE_CONTROL | {"set_battle_speed"}:
            raise TacticsError(
                "CHECKPOINT_ACTIVE", "Stop the hybrid run before starting or binding another task"
            )
        if kind in TACTICAL | GAME_CONTROL | {"start_copilot"} and (
            session.runtime_fingerprint.get("input_guard_version") != 1
        ):
            raise TacticsError(
                "INPUT_GUARD_UNAVAILABLE", "Rebuild the battle runtime before issuing device input"
            )
        if kind == "load_copilot":
            document = prepare_document(args["document"])
            documents = self.copilots[session.session_id]
            if document.copilot_id not in documents and len(documents) >= 16:
                raise TacticsError("SESSION_LIMIT", "At most 16 Copilot documents per session")

            async def load_copilot(operation: Operation) -> dict:
                existing = documents.get(document.copilot_id)
                validation = (
                    existing[1]
                    if existing
                    else await coordinator.backend(session).validate_copilot(document.json())
                )
                check_minimum_version(document, validation)
                documents[document.copilot_id] = (document, validation)
                return {
                    **document.public(),
                    "validation": validation,
                    "document_uri": f"maatactics://sessions/{session.session_id}/copilots/{document.copilot_id}.json",
                }

            return coordinator.schedule(
                session, kind, args, args.get("timeout_ms", 60000), load_copilot
            )
        if kind == "set_stage":

            async def bind_stage(operation: Operation) -> dict:
                stage = await coordinator.backend(session).set_stage(args["stage_name"])
                coordinator.bind_stage(session, stage)
                return {"epoch": session.epoch, "stage": stage}

            return coordinator.schedule(session, kind, args, 2000, bind_stage)
        if kind in TACTICAL | {"start_battle", "start_copilot", "set_battle_speed"} and (
            not session.stage or session.control_owner != "agent"
        ):
            raise TacticsError("STAGE_UNSUPPORTED", "Bind a validated stage before acting")
        if kind == "scan_operator_roster":
            return scan_operator_roster(
                session,
                args,
                self.rosters,
                coordinator,
            )
        coordinator.require_snapshot(session, args["expected_snapshot_id"])
        if kind == "start_copilot":
            if args.get("formation", False):
                raise TacticsError("CAPABILITY_UNSUPPORTED", "Prepare the exercise squad manually")
            hybrid_enabled = args.get("hybrid", False)
            if hybrid_enabled and "hybrid_control_v1" not in session.runtime_fingerprint.get(
                "battle_features", []
            ):
                raise TacticsError(
                    "CAPABILITY_UNSUPPORTED", "Runtime has no verified hybrid-control capability"
                )
            stored = self.copilots[session.session_id].get(args["copilot_id"])
            if not stored:
                raise TacticsError("COPILOT_NOT_FOUND", "Load this document in the current session")
            document, validation = stored
            if document.stage_name not in (
                session.stage.get("stage_id"),
                session.stage.get("code"),
                session.stage.get("level_id"),
            ):
                raise TacticsError("STAGE_MISMATCH", "Copilot stage does not match the bound map")
            run_document = document.json()
            check_action_tiles(run_document, session.stage)

            async def execute_copilot(operation: Operation) -> dict:
                progress = initial_progress()
                operation.result = {
                    "copilot_id": document.copilot_id,
                    "run_id": operation.operation_id,
                    "progress": progress,
                    "validation": validation,
                }
                session.control_owner = "copilot"
                try:
                    before = await self._capture(session)
                    operation.before_snapshot_id = before.snapshot_id
                    if (
                        before.vision.get("exercise_formation") is not True
                        or before.pause_observation["state"] != "unknown"
                    ):
                        raise TacticsError(
                            "COPILOT_START_PRECONDITION",
                            "Copilot requires a verified exercise formation",
                        )
                    if hybrid_enabled:
                        run_document["stage_name"] = session.stage["stage_id"]
                    arguments = (
                        run_document,
                        args.get("formation", False),
                        lambda event: record_progress(progress, event),
                    )
                    result = (
                        await coordinator.backend(session).execute_copilot(*arguments, hybrid=True)
                        if hybrid_enabled
                        else await coordinator.backend(session).execute_copilot(*arguments)
                    )
                    operation.after_snapshot_id = (
                        await self._capture_after_input(session)
                    ).snapshot_id
                    return {**operation.result, **result}
                finally:
                    # Copilot has private operator/skill caches; never resume a stale Agent context.
                    coordinator.invalidate(session)

            receipt = coordinator.schedule(
                session, kind, args, args.get("timeout_ms", 600000), execute_copilot
            )
            if hybrid_enabled:
                coordinator.hybrid_runs[session.session_id] = HybridRun(
                    receipt["operation_id"], document
                )
            return receipt
        if kind == "set_battle_speed":
            if "absolute_speed" not in session.runtime_fingerprint.get("battle_features", []):
                raise TacticsError(
                    "CAPABILITY_UNSUPPORTED", "Runtime has no verified absolute-speed control"
                )
            desired_speed = args["speed"]

            async def control_speed(operation: Operation) -> dict:
                before = await self._capture(session)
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
                    after = await self._capture_after_input(session, issued=issued)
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
        if kind in GAME_CONTROL:
            desired = (
                "paused"
                if kind == "pause_battle"
                or (kind == "start_battle" and args.get("pause_at_start", True))
                else "running"
            )

            async def control_pause(operation: Operation) -> dict:
                before = await self._capture(session)
                operation.before_snapshot_id = before.snapshot_id
                observed = before.battle_input_state
                startup = {}
                startup_issued = False
                if kind in PAUSE_CONTROL and observed == "unknown":
                    for _ in range(3):
                        before = await self._capture(session)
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
                        before = await self._capture_after_input(session)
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
                    after = await self._capture_after_input(
                        session, issued=issued or startup_issued
                    )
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
        if "location" in args:
            x, y = args["location"]
            if x >= session.stage["width"] or y >= session.stage["height"]:
                raise TacticsError("INVALID_LOCATION", "Location is outside the stage grid")
        elif session.runtime_fingerprint.get("battle_abi_version") != 1:
            raise TacticsError(
                "CAPABILITY_UNSUPPORTED", "Named targets require persistent native context"
            )
        action = tactical_action(kind, args)

        async def execute(operation: Operation) -> dict:
            before = await self._capture(session)
            operation.before_snapshot_id = before.snapshot_id
            if before.battle_input_state == "unknown":
                for _ in range(3):
                    before = await self._capture(session)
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
            operation.after_snapshot_id = (await self._capture_after_input(session)).snapshot_id
            session.intent_log.append(
                {
                    "operation_id": operation.operation_id,
                    "action": action,
                    "source": "intent_log",
                    "game_effect": "unknown",
                }
            )
            operation.warnings.append(
                "Task completion does not prove input delivery or game effect."
            )
            return result

        return coordinator.schedule(session, kind, args, args.get("timeout_ms", 10000), execute)

    async def _capture_after_input(self, session: Session, *, issued: bool = True) -> Snapshot:
        try:
            return await self._capture(session)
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

    async def _capture(self, session: Session) -> Snapshot:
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
        self._prune()
        return frame

    def _prune(self) -> None:
        for sid in self.coordinator.prune():
            self.copilots.pop(sid, None)

    def battle_state(self, session: Session) -> dict:
        frame = self.frames.get(session.latest_snapshot_id)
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

    def read_resource(self, uri: str) -> tuple[str, str | bytes]:
        self._prune()
        if uri == "maatactics://about":
            return "application/json", json.dumps(
                {
                    "name": "maatactics-mcp",
                    "version": "0.1.0.dev0",
                    "license": "AGPL-3.0-only",
                    "source": "https://github.com/ZZH6821/MaaTactics",
                    "transport": "stdio",
                    "automatic_game_effect_verification": False,
                }
            )
        parsed = urlsplit(uri)
        parts = parsed.path.strip("/").split("/")
        if parsed.scheme != "maatactics" or parsed.netloc != "sessions" or len(parts) < 2:
            raise TacticsError("RESOURCE_NOT_FOUND", "Unknown resource URI")
        session = self.coordinator.get_session(parts[0])
        if len(parts) == 2 and parts[1] in {"status", "state"}:
            result = session.public() if parts[1] == "status" else self.battle_state(session)
            return "application/json", json.dumps(result)
        if len(parts) == 3 and parts[1] == "copilots" and parts[2].endswith(".json"):
            stored = self.copilots[session.session_id].get(parts[2][:-5])
            if not stored:
                raise TacticsError("COPILOT_NOT_FOUND", "Document is unknown or expired")
            return "application/json", stored[0].encoded.decode("utf-8")
        if len(parts) == 3 and parts[1] == "snapshots":
            frame_id, _, suffix = parts[2].rpartition(".")
            frame = self.frames.get(frame_id)
            if not frame or frame.session_id != session.session_id:
                raise TacticsError("RESOURCE_EXPIRED", "Screenshot is unknown or has expired")
            if suffix == "png":
                return "image/png", frame.png
            if suffix == "json":
                return "application/json", json.dumps(frame.public())
        if (
            len(parts) == 5
            and parts[1] == "runs"
            and parts[3] == "revisions"
            and parts[4].endswith(".json")
        ):
            run = self.hybrid_runs.get(session.session_id)
            try:
                revision = int(parts[4][:-5])
                plan = run.revisions[revision] if run and run.run_id == parts[2] else None
            except (ValueError, KeyError):
                plan = None
            if plan is None:
                raise TacticsError("RESOURCE_EXPIRED", "Plan revision is unknown or expired")
            return "application/json", json.dumps(
                {"run_id": run.run_id, "revision": revision, **plan}, ensure_ascii=False
            )
        raise TacticsError("RESOURCE_NOT_FOUND", "Unknown resource URI")

    async def close(self) -> None:
        await self.coordinator.close()
