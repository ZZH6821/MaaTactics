"""Own session state and coordinate access to the device operation lane."""

import asyncio
import hashlib
import json
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from maatactics.domain import Operation, Session, Snapshot, TacticsError, utc_now
from maatactics.ports import BattleBackend

TERMINAL = {"completed", "failed", "cancelled", "timed_out"}
TACTICAL = {"deploy_operator", "retreat_operator", "use_skill"}
PAUSE_CONTROL = {"pause_battle", "resume_battle"}
GAME_CONTROL = PAUSE_CONTROL | {"start_battle", "set_battle_speed"}
HYBRID_HANDOFF = {"pause_copilot", "resume_copilot"}
MAY_INPUT = (
    TACTICAL
    | GAME_CONTROL
    | HYBRID_HANDOFF
    | {
        "start_copilot",
        "scan_operator_roster",
        "start_game",
    }
)


def request_fingerprint(kind: str, args: dict) -> str:
    encoded = json.dumps([kind, args], sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class _HybridLane:
    """Track the background operation and notify Copilot of native updates or invalidation."""

    run_id: str
    record_state: Callable[[dict], None]
    invalidate: Callable[[], None]


class SessionCoordinator:
    def __init__(self):
        self.sessions: dict[str, Session] = {}
        self.backends: dict[str, BattleBackend] = {}
        self.current_session_id: str | None = None
        self.frames: OrderedDict[str, Snapshot] = OrderedDict()
        self.tasks: dict[str, asyncio.Task] = {}
        self._hybrid_lanes: dict[str, _HybridLane] = {}
        self._reader: asyncio.Task | None = None
        self._control_lock = asyncio.Lock()
        self._closing = False
        self._cleaning: set[str] = set()

    @property
    def current_session(self) -> Session | None:
        return self.sessions.get(self.current_session_id)

    def require_open(self) -> None:
        if self._closing:
            raise TacticsError("SESSION_INVALID", "Service is shutting down")

    def open_session(
        self, profile: str, backend: BattleBackend, *, roster_account: str | None
    ) -> Session:
        session = Session(profile, roster_account=roster_account)
        self.sessions[session.session_id] = session
        self.backends[session.session_id] = backend
        self.current_session_id = session.session_id
        return session

    def backend(self, session: Session) -> BattleBackend:
        return self.backends[session.session_id]

    def record_runtime(self, session: Session, fingerprint: dict) -> None:
        session.runtime_fingerprint = fingerprint

    def mark_connected(self, session: Session) -> None:
        session.connected = True
        session.last_health_check_at = utc_now()
        session.status = "connected"

    def record_snapshot(self, session: Session, frame: Snapshot) -> None:
        self.frames[frame.snapshot_id] = frame
        session.latest_snapshot_id = frame.snapshot_id
        session.last_health_check_at = frame.capture_completed_at
        self._prune_snapshots(time.monotonic())

    def bind_stage(self, session: Session, stage: dict, *, executing: bool = False) -> None:
        self.invalidate(session)
        session.stage = stage
        session.control_owner = "agent"
        session.status = "executing" if executing else "ready"

    async def read_snapshot(
        self, session: Session, capture: Callable[[Session], Awaitable[Snapshot]]
    ) -> Snapshot:
        self.require_idle(session)
        self._reader = asyncio.current_task()
        try:
            # Cold native OCR/ONNX initialization can exceed ten seconds.
            return await asyncio.wait_for(capture(session), 30)
        except (TimeoutError, asyncio.CancelledError):
            await self._quiesce(session)
            raise TacticsError(
                "TIMEOUT", "Capture cancelled or timed out; session must be reobserved"
            ) from None
        except Exception:
            await self._quiesce(session)
            raise
        finally:
            self._reader = None

    def get_session(self, session_id: str) -> Session:
        session = self.sessions.get(session_id)
        if not session:
            raise TacticsError("SESSION_INVALID", "Unknown or expired session")
        if session.closed_monotonic and time.monotonic() - session.closed_monotonic > 300:
            raise TacticsError("SESSION_INVALID", "Closed session retention has expired")
        return session

    def require_epoch(self, session: Session, epoch: int) -> None:
        if epoch != session.epoch:
            raise TacticsError("EPOCH_MISMATCH", "The session context has changed; reobserve")

    def require_snapshot(self, session: Session, snapshot_id: str) -> Snapshot:
        frame = self.frames.get(snapshot_id)
        if (
            not frame
            or frame.session_id != session.session_id
            or frame.snapshot_id != session.latest_snapshot_id
            or frame.epoch != session.epoch
            or frame.public()["age_ms"] > 5000
        ):
            raise TacticsError(
                "STALE_OBSERVATION", "A current snapshot no older than 5 seconds is required"
            )
        return frame

    def _control_pending(self, session: Session) -> bool:
        return any(
            session.operations[oid].lifecycle not in TERMINAL for oid in session.controls.values()
        )

    def _lane_busy(self, session: Session, *, active_run_id: str | None = None) -> bool:
        return (
            session.active_operation_id not in (None, active_run_id)
            or self._reader is not None
            or self._control_pending(session)
        )

    def require_idle(self, session: Session) -> None:
        if session.session_id in self._hybrid_lanes and session.control_owner != "agent":
            raise TacticsError("BUSY", "Copilot has not yielded the execution lane", retryable=True)
        if self._lane_busy(session):
            raise TacticsError("BUSY", "A device operation is already in flight", retryable=True)
        if not session.connected or session.status in {"faulted", "closed"}:
            raise TacticsError("DEVICE_DISCONNECTED", "Session has no usable device connection")

    def require_handoff_lane(self, session: Session, run_id: str) -> None:
        if self._lane_busy(session, active_run_id=run_id):
            raise TacticsError("BUSY", "A foreground operation is in flight", retryable=True)

    def register_hybrid_run(
        self,
        session: Session,
        run_id: str,
        *,
        record_state: Callable[[dict], None],
        invalidate: Callable[[], None],
    ) -> None:
        self._hybrid_lanes[session.session_id] = _HybridLane(run_id, record_state, invalidate)

    def hybrid_run_active(self, session: Session, run_id: str) -> bool:
        lane = self._hybrid_lanes.get(session.session_id)
        return lane is not None and lane.run_id == run_id

    def require_no_hybrid_run(self, session: Session, message: str) -> None:
        if session.session_id in self._hybrid_lanes:
            raise TacticsError("CHECKPOINT_ACTIVE", message)

    def begin_copilot(self, session: Session) -> None:
        self.check_stop_requested(session)
        session.control_owner = "copilot"

    def check_hybrid_operation(self, session: Session, operation: Operation, run_id: str) -> None:
        self.check_stop_requested(session)
        if not self.hybrid_run_active(session, run_id):
            raise TacticsError("HYBRID_ENDED", "This hybrid run can no longer be resumed")
        if session.active_operation_id != operation.operation_id:
            raise TacticsError("BUSY", "Hybrid operation no longer holds the execution lane")

    def begin_hybrid_handoff(self, session: Session, operation: Operation, run_id: str) -> None:
        self.check_hybrid_operation(session, operation, run_id)
        if operation.kind == "pause_copilot" and session.control_owner != "agent":
            self._advance_epoch(session)
        session.control_owner = "handoff"

    def finish_hybrid_takeover(self, session: Session, operation: Operation, run_id: str) -> None:
        self.check_hybrid_operation(session, operation, run_id)
        session.control_owner = "agent"
        session.status = "ready"

    def prepare_hybrid_resume(self, session: Session, operation: Operation, run_id: str) -> None:
        self.check_hybrid_operation(session, operation, run_id)
        self._advance_epoch(session)

    def finish_hybrid_resume(self, session: Session, operation: Operation, run_id: str) -> bool:
        # The parent can finish and invalidate the lane before the native acknowledgment.
        if not self.hybrid_run_active(session, run_id):
            return False
        self.check_hybrid_operation(session, operation, run_id)
        session.control_owner = "copilot"
        session.active_operation_id = run_id
        session.status = "executing"
        return True

    def find_duplicate(self, session: Session, kind: str, args: dict) -> dict | None:
        request_id = args["request_id"]
        fingerprint = request_fingerprint(kind, args)
        previous = session.requests.get(request_id)
        if previous:
            if previous[0] != fingerprint:
                raise TacticsError(
                    "REQUEST_CONFLICT", "request_id was already used with different parameters"
                )
            return session.operations[previous[1]].public()
        return None

    def prepare_operation(self, session: Session, kind: str, args: dict) -> dict | None:
        duplicate = self.find_duplicate(session, kind, args)
        if duplicate:
            return duplicate
        self.require_epoch(session, args["epoch"])
        self.require_idle(session)
        if kind not in TACTICAL | PAUSE_CONTROL | {"set_battle_speed"}:
            self.require_no_hybrid_run(
                session, "Stop the hybrid run before starting or binding another task"
            )
        return None

    def require_input_guard(self, session: Session) -> None:
        if session.runtime_fingerprint.get("input_guard_version") != 1:
            raise TacticsError(
                "INPUT_GUARD_UNAVAILABLE", "Rebuild the battle runtime before issuing device input"
            )

    def require_agent_stage(self, session: Session) -> dict:
        if not session.stage or session.control_owner != "agent":
            raise TacticsError("STAGE_UNSUPPORTED", "Bind a validated stage before acting")
        return session.stage

    def schedule(
        self,
        session: Session,
        kind: str,
        args: dict,
        timeout_ms: int,
        work: Callable[[Operation], Awaitable[dict]],
        *,
        opening: bool = False,
    ) -> dict:
        if len(session.operations) >= 1000:
            raise TacticsError(
                "SESSION_LIMIT", "Session operation limit reached; open a new session"
            )
        operation = Operation(session.session_id, session.epoch, kind, timeout_ms)
        session.operations[operation.operation_id] = operation
        if "request_id" in args:
            session.requests[args["request_id"]] = (
                request_fingerprint(kind, args),
                operation.operation_id,
            )
        session.active_operation_id = operation.operation_id
        if not opening:
            session.status = "executing"
        self.tasks[operation.operation_id] = asyncio.create_task(
            self._run(session, operation, work, opening=opening)
        )
        return operation.public()

    def check_stop_requested(self, session: Session) -> None:
        # A stop can be accepted before its control task delivers cancellation.
        if self._control_pending(session):
            raise asyncio.CancelledError

    def _advance_epoch(self, session: Session) -> None:
        session.epoch += 1
        session.latest_snapshot_id = None

    def invalidate(self, session: Session) -> None:
        lane = self._hybrid_lanes.pop(session.session_id, None)
        if lane:
            lane.invalidate()
        self._advance_epoch(session)
        session.stage = None
        session.intent_log.clear()
        session.control_owner = "none"
        session.status = "needs_reobserve" if session.connected else "faulted"

    async def _quiesce(self, session: Session, *, close: bool = False) -> None:
        backend = self.backend(session)
        try:
            await asyncio.wait_for(backend.stop(), 3)
        except Exception:
            close = True
        if close:
            try:
                await asyncio.wait_for(backend.close(), 1)
            except Exception:
                pass
            session.connected = False
        self.invalidate(session)

    async def _cleanup_operation(
        self, session: Session, operation: Operation, *, opening: bool
    ) -> None:
        if operation.kind == "load_copilot":
            return
        # Let a concurrent stop or disconnect wait for the cleanup already in progress.
        self._cleaning.add(operation.operation_id)
        try:
            await self._quiesce(session, close=opening)
        finally:
            self._cleaning.remove(operation.operation_id)

    async def _run(
        self,
        session: Session,
        operation: Operation,
        work: Callable[[Operation], Awaitable[dict]],
        *,
        opening: bool = False,
    ) -> None:
        operation.lifecycle = "running"
        try:
            self.check_stop_requested(session)
            result = await asyncio.wait_for(work(operation), operation.timeout_ms / 1000)
            operation.result = result
            lane = self._hybrid_lanes.get(session.session_id)
            if lane and operation.kind in TACTICAL | {"set_battle_speed"} and result.get("hybrid"):
                lane.record_state(result["hybrid"])
            operation.native_task_outcome = result.get("native_task_outcome", "unknown")
            operation.input_execution = result.get("input_execution", "unknown")
            operation.game_effect = (
                result.get("game_effect", "unknown")
                if operation.kind in GAME_CONTROL | HYBRID_HANDOFF | {"start_game"}
                else "unknown"
            )
            operation.lifecycle = "completed"
        except TimeoutError:
            await self._cleanup_operation(session, operation, opening=opening)
            operation.lifecycle = "timed_out"
            operation.error = TacticsError(
                "TIMEOUT",
                "Execution deadline reached",
                effect_may_have_occurred=operation.kind in MAY_INPUT,
            ).to_dict()
        except asyncio.CancelledError:
            await self._cleanup_operation(session, operation, opening=opening)
            operation.lifecycle = "cancelled"
            operation.error = TacticsError(
                "CANCELLED",
                "Operation was cancelled",
                effect_may_have_occurred=operation.kind in MAY_INPUT,
            ).to_dict()
        except Exception as error:
            preserve_revision = (
                operation.kind == "revise_copilot"
                and isinstance(error, TacticsError)
                and error.code
                in {
                    "COPILOT_INVALID",
                    "CAPABILITY_UNSUPPORTED",
                    "CHECKPOINT_MISMATCH",
                    "EDIT_RANGE_INVALID",
                    "REPLACEMENT_INVALID",
                    "RESOURCE_TOO_LARGE",
                }
            )
            if not preserve_revision:
                await self._cleanup_operation(session, operation, opening=opening)
            operation.lifecycle = "failed"
            failure = (
                error
                if isinstance(error, TacticsError)
                else TacticsError("BACKEND_ERROR", str(error))
            )
            operation.error = failure.to_dict()
            if failure.details:
                operation.native_task_outcome = failure.details.get(
                    "native_task_outcome", "unknown"
                )
                if failure.details.get("native_action_result"):
                    operation.result["native_action_result"] = failure.details[
                        "native_action_result"
                    ]
                if failure.details.get("hybrid"):
                    operation.result["hybrid"] = failure.details["hybrid"]
        finally:
            if operation.kind == "start_copilot":
                chain_outcome = operation.result.get("progress", {}).get(
                    "native_chain_outcome", "unknown"
                )
                if chain_outcome != "unknown":
                    operation.native_task_outcome = chain_outcome
            operation.finished_at = utc_now()
            if session.active_operation_id == operation.operation_id:
                session.active_operation_id = None
            if session.status == "executing" and session.active_operation_id is None:
                session.status = "ready" if session.stage else "connected"

    def get_operation(self, session: Session, operation_id: str) -> Operation:
        if operation_id not in session.operations:
            raise TacticsError("OPERATION_NOT_FOUND", "Unknown operation")
        return session.operations[operation_id]

    def cancel(self, session: Session, operation_id: str) -> dict:
        target = self.get_operation(session, operation_id)
        if target.lifecycle in TERMINAL:
            return {**target.public(), "cancel_requested": False}
        return self.stop(session)

    def stop(self, session: Session) -> dict:
        return self._control(session, "stop_operations")

    def disconnect(self, session: Session) -> dict:
        return self._control(session, "disconnect_device")

    def _control(self, session: Session, kind: str) -> dict:
        if session.status == "closed":
            return session.operations[session.controls["disconnect_device"]].public()
        previous = session.controls.get(kind)
        if previous:
            operation = session.operations[previous]
            if (
                operation.lifecycle not in TERMINAL
                or kind == "disconnect_device"
                or (not session.active_operation_id and session.stage is None)
            ):
                return operation.public()
        operation = Operation(session.session_id, session.epoch, kind, 5000)
        session.operations[operation.operation_id] = operation
        session.controls[kind] = operation.operation_id
        session.status = "stopping"
        self.tasks[operation.operation_id] = asyncio.create_task(
            self._run_control(session, operation)
        )
        return operation.public()

    def _cancel_task(self, operation_id: str | None) -> asyncio.Task | None:
        task = self.tasks.get(operation_id)
        if task is None or task.done():
            return None
        if operation_id not in self._cleaning:
            task.cancel()
        return task

    async def _stop_session(self, session: Session) -> None:
        lane = self._hybrid_lanes.get(session.session_id)
        active_id = session.active_operation_id
        if lane and lane.run_id != active_id:
            self._cancel_task(lane.run_id)
        active = self._cancel_task(active_id)
        if active is not None:
            target = session.operations[active_id]
            await asyncio.gather(active, return_exceptions=True)
            if target.lifecycle not in TERMINAL:
                await self._quiesce(session, close=not session.connected)
                target.lifecycle = "cancelled"
                target.error = TacticsError(
                    "CANCELLED", "Cancelled before execution started"
                ).to_dict()
                target.finished_at = utc_now()
                session.active_operation_id = None
            elif session.status == "stopping" or target.lifecycle == "completed":
                await self._quiesce(session)
        else:
            if self._reader and not self._reader.done():
                self._reader.cancel()
                await asyncio.gather(self._reader, return_exceptions=True)
            await self._quiesce(session)
        if lane:
            parent = self.tasks.get(lane.run_id)
            if parent:
                await asyncio.gather(parent, return_exceptions=True)

    async def _run_control(self, session: Session, operation: Operation) -> None:
        operation.lifecycle = "running"
        try:
            async with self._control_lock:
                if session.status != "closed":
                    await self._stop_session(session)
                    if operation.kind == "disconnect_device":
                        await asyncio.wait_for(self.backend(session).close(), 1)
                        session.connected = False
                        session.status = "closed"
                        session.closed_monotonic = time.monotonic()
                operation.result = {
                    "epoch": session.epoch,
                    "status": session.status,
                    "game_paused": "unknown",
                    "new_inputs_stopped": True,
                }
                operation.lifecycle = "completed"
        except Exception as error:
            session.status = "faulted"
            session.connected = False
            operation.lifecycle = "failed"
            operation.error = TacticsError("CLEANUP_FAILED", str(error)).to_dict()
        finally:
            operation.finished_at = utc_now()

    def _prune_snapshots(self, now: float) -> None:
        while self.frames and (
            len(self.frames) > 20
            or sum(len(f.png) for f in self.frames.values()) > 64 * 1024 * 1024
            or now - next(iter(self.frames.values())).captured_monotonic > 120
        ):
            self.frames.popitem(last=False)

    def prune(self) -> list[str]:
        expired = []
        now = time.monotonic()
        self._prune_snapshots(now)
        for sid, session in list(self.sessions.items()):
            if session.closed_monotonic and now - session.closed_monotonic > 300:
                self.sessions.pop(sid)
                self.backends.pop(sid)
                expired.append(sid)
                for opid in session.operations:
                    self.tasks.pop(opid, None)
                if sid == self.current_session_id:
                    self.current_session_id = None
        return expired

    async def close(self) -> None:
        self._closing = True
        for session in list(self.sessions.values()):
            if session.status != "closed":
                receipt = self.disconnect(session)
                await self.tasks[receipt["operation_id"]]
