"""Application service over device, session, battle, and Copilot use cases."""

import asyncio
import json
import time
from collections import defaultdict, deque
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from maatactics.battle_service import BATTLE_TOOLS, BattleUseCases
from maatactics.copilot_service import HYBRID_TOOLS, CopilotUseCases
from maatactics.device_service import DeviceUseCases
from maatactics.domain import Session, Snapshot, TacticsError
from maatactics.ports import BattleBackend
from maatactics.roster import RosterStore
from maatactics.session_coordinator import SessionCoordinator


class TacticsService:
    def __init__(
        self,
        backend_factory: Callable[[], BattleBackend],
        profiles: dict[str, dict[str, Any]],
        *,
        capture_interval: float = 0.5,
        limits_enabled: bool = True,
        data_root: Path | None = None,
    ):
        self.limits_enabled = limits_enabled
        self.coordinator = SessionCoordinator()
        self.devices = DeviceUseCases(self.coordinator, backend_factory, profiles)
        self._rates: dict[str, deque] = defaultdict(deque)
        self.battle = BattleUseCases(
            self.coordinator, capture_interval=capture_interval, rate=self._rate
        )
        self.copilot = CopilotUseCases(self.coordinator, self.battle, rate=self._rate)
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
            if self.rosters is None:
                raise TacticsError("ROSTER_NOT_FOUND", "No roster storage is configured")
            return self.rosters.load(args["account_key"])
        if kind == "list_operations":
            return self.recent_operations(args.get("session_id"), args.get("limit", 20))
        session = coordinator.get_session(args["session_id"])
        if kind == "get_operation":
            self._rate("operation", 5)
            return coordinator.get_operation(session, args["operation_id"]).public()
        if kind == "get_copilot_progress":
            return await self.copilot.progress(session, args["run_id"])
        if kind == "cancel_operation":
            return coordinator.cancel(session, args["operation_id"])
        if kind == "stop_operations":
            return coordinator.stop(session)
        if kind == "disconnect_device":
            return coordinator.disconnect(session)
        if kind in BATTLE_TOOLS:
            return await self.battle.call(session, kind, args)
        if kind == "load_copilot":
            return self.copilot.load(session, args)
        if kind == "start_copilot":
            return self.copilot.start(session, args)
        if kind in HYBRID_TOOLS:
            return await self.copilot.handoff(session, kind, args)
        raise TacticsError("CAPABILITY_UNSUPPORTED", f"Unsupported tool: {kind}")

    def recent_operations(self, session_id: str | None = None, limit: int = 20) -> dict:
        if session_id is None:
            sessions = reversed(self.sessions.values())
        else:
            sessions = (self.coordinator.get_session(session_id),)
        operations = []
        for session in sessions:
            for operation in reversed(session.operations.values()):
                operations.append(operation.public())
                if len(operations) >= limit:
                    return {"schema_version": "1.0", "operations": operations}
        return {"schema_version": "1.0", "operations": operations}

    def _prune(self) -> None:
        for sid in self.coordinator.prune():
            self.copilot.discard_session(sid)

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
            result = session.public() if parts[1] == "status" else self.battle.state(session)
            return "application/json", json.dumps(result)
        if len(parts) == 3 and parts[1] == "copilots" and parts[2].endswith(".json"):
            return "application/json", self.copilot.document_resource(session, parts[2][:-5])
        if len(parts) == 3 and parts[1] == "snapshots":
            frame_id, _, suffix = parts[2].rpartition(".")
            frame = self.battle.snapshot_resource(session, frame_id)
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
            return "application/json", self.copilot.revision_resource(
                session, parts[2], parts[4][:-5]
            )
        raise TacticsError("RESOURCE_NOT_FOUND", "Unknown resource URI")

    async def close(self) -> None:
        await self.coordinator.close()
