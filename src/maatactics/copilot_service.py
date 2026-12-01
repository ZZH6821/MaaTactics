"""Copilot documents, exercise runs, and hybrid control."""

import asyncio
import json
from collections.abc import Callable
from functools import partial

from maatactics.battle_service import BattleUseCases
from maatactics.copilot import (
    CopilotDocument,
    check_action_tiles,
    check_minimum_version,
    initial_progress,
    prepare_document,
    record_progress,
)
from maatactics.domain import Operation, Session, TacticsError
from maatactics.hybrid import HybridRun
from maatactics.session_coordinator import SessionCoordinator

HYBRID_TOOLS = {"pause_copilot", "revise_copilot", "resume_copilot"}


class CopilotUseCases:
    def __init__(
        self,
        coordinator: SessionCoordinator,
        battle: BattleUseCases,
        *,
        rate: Callable[[str, int], None],
    ):
        self.coordinator = coordinator
        self.battle = battle
        self._rate = rate
        self._documents: dict[str, dict[str, tuple[CopilotDocument, dict]]] = {}
        self._hybrid_runs: dict[str, HybridRun] = {}

    def load(self, session: Session, args: dict) -> dict:
        coordinator = self.coordinator
        duplicate = coordinator.prepare_operation(session, "load_copilot", args)
        if duplicate:
            return duplicate

        document = prepare_document(args["document"])
        documents = self._documents.setdefault(session.session_id, {})
        if document.copilot_id not in documents and len(documents) >= 16:
            raise TacticsError("SESSION_LIMIT", "At most 16 Copilot documents per session")

        async def validate(_operation: Operation) -> dict:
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
            session, "load_copilot", args, args.get("timeout_ms", 60000), validate
        )

    def document_resource(self, session: Session, copilot_id: str) -> str:
        stored = self._documents.get(session.session_id, {}).get(copilot_id)
        if not stored:
            raise TacticsError("COPILOT_NOT_FOUND", "Document is unknown or expired")
        return stored[0].encoded.decode("utf-8")

    def revision_resource(self, session: Session, run_id: str, revision_name: str) -> str:
        run = self._hybrid_runs.get(session.session_id)
        try:
            revision = int(revision_name)
            plan = run.revisions[revision] if run and run.run_id == run_id else None
        except (ValueError, KeyError):
            plan = None
        if plan is None:
            raise TacticsError("RESOURCE_EXPIRED", "Plan revision is unknown or expired")
        return json.dumps({"run_id": run_id, "revision": revision, **plan}, ensure_ascii=False)

    def discard_session(self, session_id: str) -> None:
        self._documents.pop(session_id, None)
        self._hybrid_runs.pop(session_id, None)

    async def progress(self, session: Session, run_id: str) -> dict:
        coordinator = self.coordinator
        self._rate("copilot_progress", 5)
        operation = coordinator.get_operation(session, run_id)
        if operation.kind != "start_copilot":
            raise TacticsError("OPERATION_NOT_FOUND", "run_id is not a Copilot run")
        hybrid = self._hybrid_runs.get(session.session_id)
        if hybrid and hybrid.run_id == operation.operation_id:
            if coordinator.hybrid_run_active(session, run_id):
                state = await coordinator.backend(session).hybrid_state()
                if coordinator.hybrid_run_active(session, run_id):
                    hybrid.record_state(state)
            operation.result["hybrid"] = hybrid.state
        return {
            **operation.public(),
            "run_id": operation.operation_id,
            "progress": operation.result.get("progress", initial_progress()),
        }

    def start(self, session: Session, args: dict) -> dict:
        coordinator = self.coordinator
        duplicate = coordinator.prepare_operation(session, "start_copilot", args)
        if duplicate:
            return duplicate
        coordinator.require_input_guard(session)
        stage = coordinator.require_agent_stage(session)
        coordinator.require_snapshot(session, args["expected_snapshot_id"])
        if args.get("formation", False):
            raise TacticsError("CAPABILITY_UNSUPPORTED", "Prepare the exercise squad manually")
        hybrid = args.get("hybrid", False)
        if hybrid and "hybrid_control_v1" not in session.runtime_fingerprint.get(
            "battle_features", []
        ):
            raise TacticsError(
                "CAPABILITY_UNSUPPORTED", "Runtime has no verified hybrid-control capability"
            )

        stored = self._documents.get(session.session_id, {}).get(args["copilot_id"])
        if not stored:
            raise TacticsError("COPILOT_NOT_FOUND", "Load this document in the current session")
        document, validation = stored
        if document.stage_name not in (
            stage.get("stage_id"),
            stage.get("code"),
            stage.get("level_id"),
        ):
            raise TacticsError("STAGE_MISMATCH", "Copilot stage does not match the bound map")
        run_document = document.json()
        check_action_tiles(run_document, stage)
        hybrid_run = None
        if hybrid:
            run_document["stage_name"] = stage["stage_id"]

        async def run(operation: Operation) -> dict:
            progress = initial_progress()
            operation.result = {
                "copilot_id": document.copilot_id,
                "run_id": operation.operation_id,
                "progress": progress,
                "validation": validation,
            }
            try:
                coordinator.begin_copilot(session)
                before = await self.battle.capture(session)
                operation.before_snapshot_id = before.snapshot_id
                if (
                    before.vision.get("exercise_formation") is not True
                    or before.pause_observation["state"] != "unknown"
                ):
                    raise TacticsError(
                        "COPILOT_START_PRECONDITION",
                        "Copilot requires a verified exercise formation",
                    )
                execute = coordinator.backend(session).execute_copilot
                if hybrid:
                    execute = partial(execute, hybrid=True)
                result = await execute(
                    run_document,
                    args.get("formation", False),
                    lambda event: record_progress(progress, event),
                )
                operation.after_snapshot_id = (
                    await self.battle.capture_after_input(session)
                ).snapshot_id
            finally:
                # Copilot has private operator and skill caches. Invalidate the Agent context.
                coordinator.invalidate(session)
            if hybrid_run is not None and result.get("hybrid"):
                hybrid_run.record_state(result["hybrid"])
            return {**operation.result, **result}

        receipt = coordinator.schedule(
            session, "start_copilot", args, args.get("timeout_ms", 600000), run
        )
        if hybrid:
            hybrid_run = HybridRun(receipt["operation_id"], document)
            self._hybrid_runs[session.session_id] = hybrid_run
            coordinator.register_hybrid_run(
                session,
                hybrid_run.run_id,
                record_state=hybrid_run.record_state,
                invalidate=hybrid_run.invalidate,
            )
        return receipt

    def _require_hybrid_run(self, session: Session, run_id: str) -> HybridRun:
        run = self._hybrid_runs.get(session.session_id)
        if not run or run.run_id != run_id:
            raise TacticsError("HYBRID_RUN_NOT_FOUND", "No matching hybrid run")
        if not self.coordinator.hybrid_run_active(session, run_id):
            raise TacticsError("HYBRID_ENDED", "This hybrid run can no longer be resumed")
        return run

    async def handoff(self, session: Session, kind: str, args: dict) -> dict:
        coordinator = self.coordinator
        duplicate = coordinator.find_duplicate(session, kind, args)
        if duplicate:
            return duplicate
        coordinator.require_epoch(session, args["epoch"])
        run = self._require_hybrid_run(session, args["run_id"])
        coordinator.require_handoff_lane(session, run.run_id)
        if kind != "pause_copilot":
            state = await coordinator.backend(session).hybrid_state()
            duplicate = coordinator.find_duplicate(session, kind, args)
            if duplicate:
                return duplicate
            coordinator.require_epoch(session, args["epoch"])
            self._require_hybrid_run(session, run.run_id)
            coordinator.require_idle(session)
            run.record_state(state)
            run.check_lease(args)

        if kind == "revise_copilot":
            return self._revise(session, run, args)
        if kind == "resume_copilot":
            return self._resume(session, run, args)
        return coordinator.schedule(
            session,
            kind,
            args,
            args.get("timeout_ms", 60000),
            lambda operation: self._take_over(session, operation, run),
        )

    async def _take_over(self, session: Session, operation: Operation, run: HybridRun) -> dict:
        coordinator = self.coordinator
        backend = coordinator.backend(session)
        # Startup may still be capturing the exercise formation.
        while True:
            coordinator.check_hybrid_operation(session, operation, run.run_id)
            state = await backend.hybrid_state()
            if state.get("state") in {"preparing", "running", "pause_requested", "paused"}:
                break
            if state.get("state") in {"completed", "cancelled", "failed"}:
                raise TacticsError("HYBRID_ENDED", "Native run already ended")
            await asyncio.sleep(0.05)
        coordinator.check_hybrid_operation(session, operation, run.run_id)
        state = await backend.hybrid_command({"kind": "pause"})
        if state.get("state") != "paused":
            raise TacticsError("HYBRID_ENDED", "Native run ended before yielding control")
        coordinator.begin_hybrid_handoff(session, operation, run.run_id)
        run.record_state(state)
        game = await self._align_hybrid_game(session, operation, run, "paused")
        coordinator.finish_hybrid_takeover(session, operation, run.run_id)
        return {"epoch": session.epoch, "run_id": run.run_id, "hybrid": run.state, **game}

    def _revise(self, session: Session, run: HybridRun, args: dict) -> dict:
        if len(json.dumps(args["edits"], ensure_ascii=False).encode("utf-8")) > 60000:
            raise TacticsError(
                "RESOURCE_TOO_LARGE", "Revision edits exceed the native command bound"
            )
        revision, plan = run.prepare_revision(args["edits"])
        check_action_tiles(plan["document"], session.stage)
        coordinator = self.coordinator

        async def revise(operation: Operation) -> dict:
            backend = coordinator.backend(session)
            validation = await backend.validate_copilot(plan["document"])
            coordinator.check_hybrid_operation(session, operation, run.run_id)
            state = await backend.hybrid_command(
                {"kind": "revise", "edits": args["edits"], **run.lease_payload(args)}
            )
            coordinator.check_hybrid_operation(session, operation, run.run_id)
            run.record_state(state)
            if run.checkpoint["plan_revision"] != revision:
                raise TacticsError("HYBRID_STATE_MISMATCH", "Unexpected native plan revision")
            run.revisions[revision] = plan
            return {
                "epoch": session.epoch,
                "run_id": run.run_id,
                "hybrid": run.state,
                "validation": validation,
                "revision_uri": run.revision_uri(session.session_id, revision),
            }

        return coordinator.schedule(
            session, "revise_copilot", args, args.get("timeout_ms", 60000), revise
        )

    def _resume(self, session: Session, run: HybridRun, args: dict) -> dict:
        coordinator = self.coordinator
        coordinator.require_snapshot(session, args["expected_snapshot_id"])
        if (
            not session.stage
            or run.checkpoint.get("stage_name") != session.stage["stage_id"]
            or not run.checkpoint.get("context_valid")
        ):
            raise TacticsError(
                "RESUME_VALIDATION_FAILED", "Stage or native context does not match checkpoint"
            )

        async def resume(operation: Operation) -> dict:
            coordinator.begin_hybrid_handoff(session, operation, run.run_id)
            game = await self._align_hybrid_game(session, operation, run, "running")
            coordinator.prepare_hybrid_resume(session, operation, run.run_id)
            state = await coordinator.backend(session).hybrid_command(
                {"kind": "resume", **run.lease_payload(args)}
            )
            if coordinator.finish_hybrid_resume(session, operation, run.run_id):
                run.record_state(state)
            return {
                "epoch": session.epoch,
                "run_id": run.run_id,
                "hybrid": state,
                "resume_accepted": True,
                **game,
            }

        return coordinator.schedule(
            session, "resume_copilot", args, args.get("timeout_ms", 30000), resume
        )

    async def _align_hybrid_game(
        self, session: Session, operation: Operation, run: HybridRun, desired: str
    ) -> dict:
        checkpoint = run.checkpoint
        coordinator = self.coordinator
        before = await self.battle.capture(session)
        operation.before_snapshot_id = before.snapshot_id
        coordinator.check_hybrid_operation(session, operation, run.run_id)
        if session.runtime_fingerprint.get("battle_abi_version") == 1:
            observed = before.native_observation or {}
            if not observed.get("context_valid") or any(
                observed.get(key) != checkpoint.get(key)
                for key in ("context_revision", "action_sequence")
            ):
                raise TacticsError(
                    "RESUME_VALIDATION_FAILED",
                    "Observed native context no longer matches the checkpoint",
                )
        observed = before.battle_input_state
        if observed == "unknown":
            raise TacticsError(
                "RESUME_VALIDATION_FAILED", "Battle HUD cannot be aligned; no toggle issued"
            )
        issued = observed != desired
        if issued:
            await coordinator.backend(session).toggle_battle_pause(observed)
        for _ in range(3):
            after = await self.battle.capture_after_input(session, issued=issued)
            operation.after_snapshot_id = after.snapshot_id
            if after.battle_input_state == desired:
                return {
                    "game_paused": desired == "paused",
                    "game_effect": "verified",
                    "input_execution": "confirmed" if issued else "not_required",
                    "pause_click_issued": issued,
                    "verification_source": "vision",
                }
        raise TacticsError(
            "VERIFICATION_FAILED", "Game pause target not observed", effect_may_have_occurred=issued
        )
