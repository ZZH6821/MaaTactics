"""Construct the same application service for each entry point."""

import tomllib
from pathlib import Path

from maatactics.application import TacticsService
from maatactics.backends.mock import MockBackend


def create_service(config_path: Path | None) -> TacticsService:
    if config_path is None:
        return TacticsService(lambda: MockBackend(native_extensions=True), {"mock": {}})

    from maatactics.backends.maacore.backend import MaaCoreBackend

    config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    profiles = config.get("devices", {})
    if (
        not profiles
        or not isinstance(profiles, dict)
        or not all(isinstance(profile, dict) for profile in profiles.values())
    ):
        raise ValueError("config must contain at least one [devices.NAME] profile")
    data_root = Path(config.get("data_root", "runtime")).resolve()
    return TacticsService(lambda: MaaCoreBackend(data_root), profiles, data_root=data_root)
