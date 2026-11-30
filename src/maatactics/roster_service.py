"""Application use cases for offline roster reads and device scans."""

from maatactics.domain import Operation, Session, TacticsError
from maatactics.roster import RosterStore
from maatactics.session_coordinator import SessionCoordinator


def get_operator_roster(store: RosterStore | None, account_key: str) -> dict:
    if store is None:
        raise TacticsError("ROSTER_NOT_FOUND", "No roster storage is configured")
    return store.load(account_key)


def scan_operator_roster(
    session: Session,
    args: dict,
    store: RosterStore | None,
    coordinator: SessionCoordinator,
) -> dict:
    if not session.runtime_fingerprint.get("operator_roster_scan", False):
        raise TacticsError("CAPABILITY_UNSUPPORTED", "OperBox requires a full MaaCore runtime")
    account = session.roster_account
    if store is None or account is None:
        raise TacticsError(
            "ROSTER_ACCOUNT_UNCONFIGURED", "Configure roster_account before scanning"
        )
    frame = coordinator.require_snapshot(session, args["expected_snapshot_id"])
    if frame.pause_observation["state"] != "unknown":
        raise TacticsError("ROSTER_SCAN_PRECONDITION", "Open the game home screen before scanning")

    async def scan(operation: Operation) -> dict:
        operation.before_snapshot_id = frame.snapshot_id
        result = await coordinator.backend(session).scan_operator_roster()
        coordinator.check_stop_requested(session)
        outcome = result["native_task_outcome"]
        snapshot = store.save(account, session.runtime_fingerprint["version"], result["operators"])
        coordinator.invalidate(session)
        return {
            "native_task_outcome": outcome,
            "account_key": snapshot["account_key"],
            "scanned_at": snapshot["scanned_at"],
            "operator_count": len(snapshot["operators"]),
            "epoch": session.epoch,
        }

    return coordinator.schedule(
        session, "scan_operator_roster", args, args.get("timeout_ms", 300000), scan
    )
