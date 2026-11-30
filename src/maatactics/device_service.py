"""Connect devices and wake the game through the shared session coordinator."""

from collections.abc import Callable
from typing import Any

from maatactics.domain import Operation, TacticsError
from maatactics.ports import BattleBackend
from maatactics.session_coordinator import SessionCoordinator


class DeviceUseCases:
    def __init__(
        self,
        coordinator: SessionCoordinator,
        backend_factory: Callable[[], BattleBackend],
        profiles: dict[str, dict[str, Any]],
        *,
        roster_enabled: bool,
    ):
        self.coordinator = coordinator
        self.backend_factory = backend_factory
        self.profiles = profiles
        self.roster_enabled = roster_enabled

    def connect_or_start(self, kind: str, args: dict) -> dict:
        profile_name = args["device_profile"]
        if profile_name not in self.profiles:
            raise TacticsError("PROFILE_UNKNOWN", "Use a configured local device profile")
        profile = self.profiles[profile_name]
        startup = kind == "start_game"
        coordinator = self.coordinator
        session = coordinator.current_session
        if session is not None:
            duplicate = coordinator.find_duplicate(session, kind, args)
            if duplicate:
                return duplicate

        if session is None or session.status == "closed":
            opening = True
            session = coordinator.open_session(
                profile_name,
                self.backend_factory(),
                roster_account=profile.get("roster_account") if self.roster_enabled else None,
            )
        else:
            opening = False
            if not startup or session.device_profile != profile_name:
                raise TacticsError("BUSY", "Disconnect the current session first")
            coordinator.require_idle(session)
            hybrid = coordinator.hybrid_runs.get(session.session_id)
            if hybrid and hybrid.active:
                raise TacticsError(
                    "CHECKPOINT_ACTIVE", "Stop the hybrid run before waking the game"
                )
            if not session.runtime_fingerprint.get("game_startup", False):
                raise TacticsError(
                    "CAPABILITY_UNSUPPORTED", "Configure game startup for this runtime"
                )

        backend = coordinator.backend(session)

        async def connect(_operation: Operation) -> dict:
            if opening:
                if startup:
                    await backend.prepare_game_start(profile)
                coordinator.record_runtime(session, await backend.connect(profile))
            result = await backend.start_game() if startup else session.runtime_fingerprint
            reused_for_startup = startup and not opening
            if reused_for_startup:
                await backend.stop()
            coordinator.check_stop_requested(session)
            if reused_for_startup:
                coordinator.invalidate(session)
            coordinator.mark_connected(session)
            return {**result, "epoch": session.epoch} if startup else result

        return coordinator.schedule(
            session,
            kind,
            args,
            args.get("timeout_ms", 300000 if startup else 30000),
            connect,
            opening=opening,
        )
