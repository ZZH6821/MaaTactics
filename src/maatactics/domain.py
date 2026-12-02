"""Application models; deliberately independent of MCP and native bindings."""

import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


class TacticsError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        effect_may_have_occurred: bool = False,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.effect_may_have_occurred = effect_may_have_occurred
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": str(self),
            "retryable": self.retryable,
            "effect_may_have_occurred": self.effect_may_have_occurred,
            "recovery": "Inspect operation and session; reobserve before issuing a new action.",
            **({"details": self.details} if self.details is not None else {}),
        }


@dataclass(frozen=True)
class TacticalAction:
    kind: Literal["deploy", "retreat", "skill"]
    name: str | None = None
    location: tuple[int, int] | None = None
    direction: str | None = None

    def __post_init__(self) -> None:
        if self.location is not None and (
            len(self.location) != 2
            or any(type(value) is not int or value < 0 for value in self.location)
        ):
            raise ValueError("location must contain two non-negative integers")
        if self.kind == "deploy":
            if self.name is None or self.location is None or self.direction is None:
                raise ValueError("Deployment requires a name, location and direction")
        elif (self.name is None) == (self.location is None):
            raise ValueError("Specify exactly one of name or location")

    def intent(self) -> dict[str, Any]:
        """Serialize the action using the existing battle state intent format."""
        intent: dict[str, Any] = {"type": self.kind.title()}
        if self.name is not None:
            intent["name"] = self.name
        if self.location is not None:
            intent["location"] = list(self.location)
        if self.direction is not None:
            intent["direction"] = self.direction
        if self.kind == "skill":
            intent["timeout"] = 0
        return intent


@dataclass
class Operation:
    session_id: str
    epoch: int
    kind: str
    timeout_ms: int
    operation_id: str = field(default_factory=lambda: new_id("op"))
    lifecycle: str = "accepted"
    accepted_at: str = field(default_factory=utc_now)
    finished_at: str | None = None
    native_task_outcome: str = "unknown"
    input_execution: str = "unknown"
    game_effect: str = "unknown"
    before_snapshot_id: str | None = None
    after_snapshot_id: str | None = None
    result: dict[str, Any] = field(default_factory=dict)
    error: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        deadline = datetime.fromisoformat(self.accepted_at.replace("Z", "+00:00")) + timedelta(
            milliseconds=self.timeout_ms
        )
        return {
            "schema_version": "1.0",
            "request_status": "accepted",
            **asdict(self),
            "deadline_at": deadline.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        }


@dataclass
class Snapshot:
    session_id: str
    epoch: int
    png: bytes
    width: int
    height: int
    capture_started_at: str
    capture_completed_at: str
    snapshot_id: str = field(default_factory=lambda: new_id("frame"))
    captured_monotonic: float = field(default_factory=time.monotonic)
    pause_observation: dict[str, Any] = field(default_factory=dict)
    native_observation: dict[str, Any] | None = None
    native_observation_error: dict[str, Any] | None = None
    analysis_completed_at: str | None = None

    @property
    def vision(self) -> dict[str, Any]:
        return (self.native_observation or {}).get("vision", {})

    @property
    def battle_input_state(self) -> str:
        if self.vision.get("verified_battle_hud") is True:
            return self.pause_observation["state"]
        return "unknown"

    def public(self) -> dict[str, Any]:
        prefix = f"maatactics://sessions/{self.session_id}/snapshots/{self.snapshot_id}"
        return {
            "schema_version": "1.0",
            "snapshot_id": self.snapshot_id,
            "session_id": self.session_id,
            "epoch": self.epoch,
            "capture_started_at": self.capture_started_at,
            "capture_completed_at": self.capture_completed_at,
            "observed_at": self.capture_completed_at,
            "width": self.width,
            "height": self.height,
            "mime_type": "image/png",
            "image_uri": f"{prefix}.png",
            "metadata_uri": f"{prefix}.json",
            "age_ms": int((time.monotonic() - self.captured_monotonic) * 1000),
            "pause_observation": self.pause_observation,
            "battle_input_state": self.battle_input_state,
            "exercise_formation_verified": self.vision.get("exercise_formation") is True,
            "analysis_completed_at": self.analysis_completed_at,
            "native_observation_error": self.native_observation_error,
        }


@dataclass
class Session:
    device_profile: str
    session_id: str = field(default_factory=lambda: new_id("s"))
    epoch: int = 1
    status: str = "connecting"
    control_owner: str = "none"
    connected: bool = False
    last_health_check_at: str | None = None
    stage: dict[str, Any] | None = None
    runtime_fingerprint: dict[str, Any] = field(default_factory=dict)
    latest_snapshot_id: str | None = None
    active_operation_id: str | None = None
    intent_log: list[dict[str, Any]] = field(default_factory=list)
    operations: dict[str, Operation] = field(default_factory=dict)
    requests: dict[str, tuple[str, str]] = field(default_factory=dict)
    controls: dict[str, str] = field(default_factory=dict)
    closed_monotonic: float | None = None
    roster_account: str | None = None

    def public(self) -> dict[str, Any]:
        guarded_input = self.runtime_fingerprint.get("input_guard_version") == 1
        return {
            "schema_version": "1.0",
            "session_id": self.session_id,
            "epoch": self.epoch,
            "device_profile": self.device_profile,
            "roster_account": self.roster_account,
            "status": self.status,
            "control_owner": self.control_owner,
            "connected": self.connected,
            "last_health_check_at": self.last_health_check_at,
            "stage": self.stage,
            "active_operation_id": self.active_operation_id,
            "latest_snapshot_id": self.latest_snapshot_id,
            "runtime_fingerprint": self.runtime_fingerprint,
            "game_phase": "unknown",
            "capabilities": {
                "coordinate_actions": guarded_input,
                "structured_vision": self.runtime_fingerprint.get("battle_abi_version", 0) == 1,
                "persistent_battle_context": self.runtime_fingerprint.get("battle_abi_version", 0)
                == 1,
                "named_actions": guarded_input
                and self.runtime_fingerprint.get("battle_abi_version", 0) == 1,
                "absolute_speed_control": guarded_input
                and "absolute_speed" in self.runtime_fingerprint.get("battle_features", []),
                "automatic_game_effect_verification": False,
                "game_pause": guarded_input,
                "exercise_start": guarded_input,
                "game_startup": self.runtime_fingerprint.get("game_startup", False),
                "supported_state_fields": ["paused"]
                + (
                    [
                        "cost",
                        "kills",
                        "total_kills",
                        "battle_speed",
                        "deployable_operators",
                        "deployed_operators",
                        "skill_states",
                    ]
                    if self.runtime_fingerprint.get("battle_abi_version", 0) == 1
                    else []
                ),
                "automatic_ready_actions": False,
                "precise_frame_step": False,
                "copilot": guarded_input,
                "operator_roster_scan": self.roster_account is not None
                and self.runtime_fingerprint.get("operator_roster_scan", False),
                "hybrid_control": guarded_input
                and "hybrid_control_v1" in self.runtime_fingerprint.get("battle_features", []),
            },
        }
