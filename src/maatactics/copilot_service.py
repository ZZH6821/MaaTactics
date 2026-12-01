"""Application use cases for Copilot documents and exercise runs."""

from collections.abc import Awaitable, Callable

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
from maatactics.session_coordinator import SessionCoordinator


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

    def discard_session(self, session_id: str) -> None:
        self._documents.pop(session_id, None)

    async def progress(self, session: Session, run_id: str) -> dict:
        coordinator = self.coordinator
        self._rate("copilot_progress", 5)
        operation = coordinator.get_operation(session, run_id)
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

    def start(self, session: Session, args: dict) -> dict:
        duplicate = self.coordinator.prepare_operation(session, "start_copilot", args)
        if duplicate:
            return duplicate
        stage = self.require_exercise_context(session, args)
        receipt, _ = self.schedule_run(session, args, stage)
        return receipt

    def require_exercise_context(self, session: Session, args: dict) -> dict:
        coordinator = self.coordinator
        coordinator.require_input_guard(session)
        stage = coordinator.require_agent_stage(session)
        coordinator.require_snapshot(session, args["expected_snapshot_id"])
        if args.get("formation", False):
            raise TacticsError("CAPABILITY_UNSUPPORTED", "Prepare the exercise squad manually")
        return stage

    def schedule_run(
        self,
        session: Session,
        args: dict,
        stage: dict,
        *,
        execute: Callable[[dict, bool, Callable[[dict], None]], Awaitable[dict]] | None = None,
    ) -> tuple[dict, CopilotDocument]:
        coordinator = self.coordinator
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

        async def run(operation: Operation) -> dict:
            progress = initial_progress()
            operation.result = {
                "copilot_id": document.copilot_id,
                "run_id": operation.operation_id,
                "progress": progress,
                "validation": validation,
            }
            session.control_owner = "copilot"
            try:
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
                execute_copilot = execute or coordinator.backend(session).execute_copilot
                result = await execute_copilot(
                    run_document,
                    args.get("formation", False),
                    lambda event: record_progress(progress, event),
                )
                operation.after_snapshot_id = (
                    await self.battle.capture_after_input(session)
                ).snapshot_id
                return {**operation.result, **result}
            finally:
                # Copilot has private operator and skill caches. Invalidate the Agent context.
                coordinator.invalidate(session)

        receipt = coordinator.schedule(
            session, "start_copilot", args, args.get("timeout_ms", 600000), run
        )
        return receipt, document
