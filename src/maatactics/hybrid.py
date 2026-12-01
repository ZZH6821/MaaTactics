"""Checkpoints and immutable plan revisions for a Copilot run bound to one Worker."""

import copy
from dataclasses import dataclass, field

from maatactics.copilot import CopilotDocument, prepare_document
from maatactics.domain import TacticsError


@dataclass
class HybridRun:
    run_id: str
    original: CopilotDocument
    state: dict = field(default_factory=lambda: {"state": "preparing"})
    revisions: dict[int, dict] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.revisions[1] = {"document": self.original.json(), "skipped_indices": []}

    def record_state(self, state: dict) -> None:
        self.state = state

    def invalidate(self) -> None:
        self.state = {**self.state, "state": "invalidated"}

    @property
    def paused(self) -> bool:
        return self.state.get("state") == "paused"

    @property
    def checkpoint(self) -> dict:
        return self.state.get("checkpoint", {})

    @staticmethod
    def lease_payload(arguments: dict) -> dict:
        return {
            key: arguments[key] for key in ("checkpoint_id", "plan_revision", "action_sequence")
        }

    def check_lease(self, arguments: dict) -> None:
        if not self.paused:
            raise TacticsError("HYBRID_NOT_PAUSED", "The hybrid run has not yielded control")
        for key, value in self.lease_payload(arguments).items():
            if value != self.checkpoint.get(key):
                raise TacticsError(
                    "CHECKPOINT_MISMATCH", "Checkpoint or plan has changed; query progress"
                )

    def prepare_revision(self, edits: list[dict]) -> tuple[int, dict]:
        revision = self.checkpoint["plan_revision"]
        if len(self.revisions) >= 16:
            raise TacticsError("SESSION_LIMIT", "At most 16 plan revisions per run")
        plan = copy.deepcopy(self.revisions[revision])
        skipped = set(plan["skipped_indices"])
        touched = set()
        minimum = self.checkpoint["next_action_index"]
        for edit in edits:
            index = edit["index"]
            if index < minimum or index >= len(plan["document"]["actions"]) or index in touched:
                raise TacticsError(
                    "EDIT_RANGE_INVALID", "Only distinct, unexecuted action indices can be edited"
                )
            touched.add(index)
            if edit["op"] == "skip":
                skipped.add(index)
            else:
                plan["document"]["actions"][index] = edit["action"]
                skipped.discard(index)
        prepare_document(plan["document"])
        plan["skipped_indices"] = sorted(skipped)
        return revision + 1, plan

    def revision_uri(self, session_id: str, revision: int) -> str:
        return f"maatactics://sessions/{session_id}/runs/{self.run_id}/revisions/{revision}.json"
