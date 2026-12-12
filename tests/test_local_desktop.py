import json
import sys
from pathlib import Path

import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters
from test_mcp_protocol import completed

from maatactics.adapters.local import LocalClient, listen
from maatactics.application import TacticsService
from maatactics.backends.mock import MockBackend
from maatactics.domain import TacticsError


async def test_desktop_control_submissions_keep_targets_after_refresh(monkeypatch):
    pytest.importorskip("tkinter")
    from maatactics.adapters.desktop import Desktop

    desktop = Desktop.__new__(Desktop)
    desktop.session = {"session_id": "s-clicked", "active_operation_id": "op-clicked"}
    desktop.operations = {
        "op-clicked": {"session_id": "s-clicked", "operation_id": "op-clicked"},
    }
    scheduled = []
    calls = []

    def submit(action, *, control):
        assert control
        scheduled.append(action)

    async def call(kind, args):
        calls.append((kind, args))

    monkeypatch.setattr(desktop, "submit", submit)
    monkeypatch.setattr(desktop, "call", call)
    desktop.cancel()
    desktop.control("stop_operations")
    desktop.control("disconnect_device")

    desktop.session = {"session_id": "s-next", "active_operation_id": "op-next"}
    desktop.operations = {"op-next": {"session_id": "s-next", "operation_id": "op-next"}}
    for action in scheduled:
        await action()

    assert calls == [
        ("cancel_operation", {"session_id": "s-clicked", "operation_id": "op-clicked"}),
        ("stop_operations", {"session_id": "s-clicked"}),
        ("disconnect_device", {"session_id": "s-clicked"}),
    ]


async def test_desktop_and_stdio_share_operations_and_device_input(tmp_path):
    backend = MockBackend(native_extensions=True, hang=True)
    service = TacticsService(lambda: backend, {"mock": {}})
    server = await listen(service, "test-token", 0)
    endpoint = tmp_path / "desktop.json"
    endpoint.write_text(
        json.dumps({"port": server.sockets[0].getsockname()[1], "token": "test-token"}),
        encoding="utf-8",
    )
    gui = LocalClient(endpoint, source="gui")
    agent_parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "maatactics.adapters.mcp.server", "--attach", str(endpoint)],
    )
    try:
        async with Client(agent_parameters, read_timeout_seconds=10) as agent:
            start = await gui.call(
                "start_game", {"device_profile": "mock", "request_id": "startup"}
            )
            startup = await completed(agent, start)
            assert startup["source"] == "gui" and startup["result"]["home_verified"]
            sid = startup["session_id"]
            ref = {"session_id": sid, "epoch": startup["result"]["epoch"]}
            document = json.loads(
                (Path(__file__).parents[1] / "examples/copilot/1-7-exercise-smoke.json").read_text(
                    encoding="utf-8"
                )
            )
            load = await gui.call(
                "load_copilot", {**ref, "document": document, "request_id": "load"}
            )
            loaded = await completed(agent, load)
            bound = await gui.call(
                "set_stage",
                {**ref, "stage_name": loaded["result"]["stage_name"], "request_id": "map"},
            )
            ref["epoch"] = (await completed(agent, bound))["result"]["epoch"]
            shot = await gui.call("get_screenshot", ref)
            assert shot["exercise_formation_verified"]
            mime, png = await gui.read_resource(shot["image_uri"])
            assert mime == "image/png" and png.startswith(b"\x89PNG")
            assert (await agent.read_resource(shot["image_uri"])).contents[0].mime_type == mime

            args = {
                **ref,
                "request_id": "run-once",
                "expected_snapshot_id": shot["snapshot_id"],
                "copilot_id": loaded["result"]["copilot_id"],
            }
            started = await gui.call("start_copilot", args)
            assert (await gui.call("start_copilot", args))["operation_id"] == started[
                "operation_id"
            ]
            current = await gui.request("desktop_status")
            assert current["session"]["active_operation_id"] == started["operation_id"]
            found = await agent.call_tool("list_operations", {"session_id": sid, "limit": 1})
            assert found.structured_content["operations"][0]["source"] == "gui"
            competing = await agent.call_tool("get_screenshot", ref)
            assert competing.structured_content["error"]["code"] == "BUSY"

            stop = await gui.call(
                "cancel_operation", {"session_id": sid, "operation_id": started["operation_id"]}
            )
            assert (await completed(agent, stop))["result"]["new_inputs_stopped"]
            assert (await completed(agent, started))["lifecycle"] == "cancelled"
            # Query with a new desktop client after the agent submits a task.
            wake = await agent.call_tool(
                "start_game", {"device_profile": "mock", "request_id": "wake"}
            )
            assert not wake.is_error, wake
            assert (await completed(agent, wake.structured_content))["source"] == "mcp"

        reopened = await LocalClient(endpoint, source="gui").request("desktop_status")
        assert reopened["session"]["connected"]
        assert reopened["operations"][0]["kind"] == "start_game"
        assert reopened["operations"][0]["source"] == "mcp"
    finally:
        server.close()
        await server.wait_closed()
        await service.close()


async def test_local_transport_requires_token_and_checks_arguments(tmp_path):
    service = TacticsService(MockBackend, {"mock": {}})
    server = await listen(service, "valid-token", 0)
    async with server:
        endpoint = tmp_path / "desktop.json"
        port = server.sockets[0].getsockname()[1]
        endpoint.write_text(json.dumps({"port": port, "token": "wrong"}), encoding="utf-8")
        client = LocalClient(endpoint, source="gui")
        with pytest.raises(TacticsError, match="Invalid local service token"):
            await client.request("desktop_status")
        endpoint.write_text(json.dumps({"port": port, "token": "valid-token"}), encoding="utf-8")
        with pytest.raises(TacticsError) as error:
            await client.call("connect_device", {"device_profile": "mock"})
        assert error.value.code == "INVALID_ARGUMENT"
        assert (await client.request("desktop_status"))["session"]["status"] == "no_session"
    await service.close()
