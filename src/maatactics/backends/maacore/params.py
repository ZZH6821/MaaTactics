"""SingleStep wire format verified against the pinned MAA source."""

from typing import Any

from maatactics.domain import TacticalAction


def stage_params(stage_name: str) -> dict[str, Any]:
    if not isinstance(stage_name, str) or not stage_name.strip():
        raise ValueError("stage_name must be a non-empty string")
    return {"type": "copilot", "subtype": "stage", "details": {"stage_name": stage_name}}


def action_params(action: dict[str, Any]) -> dict[str, Any]:
    return {"type": "copilot", "subtype": "action", "details": {"actions": [dict(action)]}}


def encode_tactical_action(action: TacticalAction) -> dict[str, Any]:
    if action.kind == "deploy":
        return {
            "type": "Deploy",
            "name": action.name,
            "location": list(action.location),
            "direction": action.direction,
        }
    target = (
        {"location": list(action.location)}
        if action.location is not None
        else {"name": action.name}
    )
    if action.kind == "retreat":
        return {"type": "Retreat", **target}
    if action.kind == "skill":
        return {"type": "Skill", **target, "timeout": 0}
    raise ValueError(f"Unsupported tactical action: {action.kind}")
