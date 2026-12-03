from unittest.mock import AsyncMock

import pytest

from maatactics.backends.maacore.backend import MaaCoreBackend
from maatactics.backends.maacore.params import action_params, stage_params
from maatactics.backends.maacore.probe import run_contract
from maatactics.domain import TacticalAction


class ProbeAPI:
    def __init__(self):
        self.calls = []

    def initialize(self, path):
        self.calls.append("initialize")

    def version(self):
        return "fake"

    def append(self, task_type, params):
        self.calls.append("append")
        assert task_type == "SingleStep"
        if params["subtype"] == "stage":
            return 1 if params["details"]["stage_name"] == "1-7" else 0
        return 2 if "actions" in params["details"] else 0

    def close(self):
        self.calls.append("close")


def test_probe_can_only_load_enqueue_and_close(tmp_path):
    api = ProbeAPI()
    report = run_contract(api, tmp_path)
    assert report["passed"]
    assert api.calls == ["initialize", "append", "append", "append", "append", "close"]
    assert not report["device_connected"] and not report["tasks_started"]


def test_probe_closes_on_initialization_failure(tmp_path):
    api = ProbeAPI()

    def fail(_):
        raise RuntimeError("bad resources")

    api.initialize = fail
    assert not run_contract(api, tmp_path)["passed"]
    assert api.calls == ["close"]


def test_probe_checks_configured_startup_and_roster_without_starting_tasks(tmp_path):
    class FullProbeAPI(ProbeAPI):
        def initialize(self, path, **options):
            super().initialize(path)
            assert options == {"startup_client_type": "Official", "guard_roster": True}

        def append(self, task_type, params):
            if task_type == "StartUp":
                assert params == {"client_type": "Official", "start_game_enabled": False}
                self.calls.append(task_type)
                return 3
            if task_type == "OperBox":
                assert not params
                self.calls.append(task_type)
                return 4
            return super().append(task_type, params)

    api = FullProbeAPI()
    report = run_contract(api, tmp_path, client_type="Official", guard_roster=True)
    assert report["passed"]
    assert api.calls[-3:] == ["StartUp", "OperBox", "close"]
    assert not report["device_connected"] and not report["tasks_started"]


def test_source_contract_wraps_actions():
    assert action_params({"type": "Skill", "location": [2, 3], "timeout": 0})["details"] == {
        "actions": [{"type": "Skill", "location": [2, 3], "timeout": 0}]
    }
    assert stage_params("1-7")["details"]["stage_name"] == "1-7"


@pytest.mark.parametrize("hybrid", [False, True])
@pytest.mark.parametrize(
    ("action", "encoded"),
    [
        (
            TacticalAction("deploy", name="芬", location=(4, 3), direction="Right"),
            {"type": "Deploy", "name": "芬", "location": [4, 3], "direction": "Right"},
        ),
        (TacticalAction("retreat", name="芬"), {"type": "Retreat", "name": "芬"}),
        (
            TacticalAction("skill", location=(2, 3)),
            {"type": "Skill", "location": [2, 3], "timeout": 0},
        ),
    ],
)
async def test_maacore_encodes_tactical_actions_for_single_step_and_hybrid(
    tmp_path, monkeypatch, hybrid, action, encoded
):
    backend = MaaCoreBackend(tmp_path)
    backend.hybrid_active = hybrid
    evidence = {"engine_return": True}
    rpc = AsyncMock(return_value={"native_action_result": evidence})
    hybrid_command = AsyncMock(return_value={"last_command": {"action_result": evidence}})
    monkeypatch.setattr(backend, "_rpc", rpc)
    monkeypatch.setattr(backend, "hybrid_command", hybrid_command)

    result = await backend.execute(action)

    assert result["native_action_result"] == evidence
    if hybrid:
        hybrid_command.assert_awaited_once_with({"kind": "action", "action": encoded})
        rpc.assert_not_awaited()
    else:
        rpc.assert_awaited_once_with("execute", {"action": encoded})
        hybrid_command.assert_not_awaited()
