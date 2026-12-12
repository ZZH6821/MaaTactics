"""Native-process lifecycle faults without loading MaaCore or opening a device."""

import asyncio
import hashlib
import os
import sys
import time

import pytest

from maatactics.application import TacticsService
from maatactics.backends.maacore.abi import library_name
from maatactics.backends.maacore.backend import MaaCoreBackend
from maatactics.backends.mock import MockBackend


def test_async_controller_completions_cannot_be_consumed_by_copilot_event_reader():
    import queue

    from maatactics.backends.maacore.abi import MaaCoreABI

    api = MaaCoreABI.__new__(MaaCoreABI)
    api.events = queue.Queue()
    api.async_events = queue.Queue()
    api._on_callback(20003, b'{"what":"HybridActionCompleted"}', None)
    api._on_callback(4, b'{"async_call_id":7,"details":{"ret":true}}', None)
    assert api.events.get_nowait()["message"] == 20003
    assert api.events.empty()
    assert api.async_events.get_nowait()["details"]["async_call_id"] == 7


def hung_worker(connection, _directory):
    while True:
        request = connection.recv()
        if request["command"] == "initialize":
            connection.send({"id": request["id"], "result": {"backend": "fault-fixture"}})
        else:
            time.sleep(60)


def progress_worker(connection, directory):
    from pathlib import Path

    while True:
        request = connection.recv()
        if request["command"] == "initialize":
            seeded = (Path(directory) / "user-data/cache/avatars/avatar.png").is_file()
            connection.send({"id": request["id"], "result": {"avatar_seeded": seeded}})
            continue
        if request["command"] == "execute_copilot":
            connection.send(
                {
                    "id": request["id"],
                    "event": {
                        "message": 20003,
                        "details": {"what": "CopilotAction", "details": {"action": "Deploy"}},
                    },
                }
            )
        connection.send({"id": request["id"], "result": {"native_task_outcome": "completed"}})
        if request["command"] == "close":
            return


def slow_exit_worker(connection, _directory):
    while True:
        request = connection.recv()
        connection.send({"id": request["id"], "result": {}})
        if request["command"] == "close":
            time.sleep(0.3)
            return


async def test_disconnect_allows_worker_teardown_after_close_reply(tmp_path, monkeypatch):
    from maatactics.backends.maacore import backend as module

    monkeypatch.setattr(module, "worker_main", slow_exit_worker)
    library = tmp_path / library_name()
    library.write_bytes(b"IPC fixture")
    profile = {
        "runtime_root": str(tmp_path),
        "adb_path": sys.executable,
        "expected_sha256": hashlib.sha256(library.read_bytes()).hexdigest(),
    }
    backend = MaaCoreBackend(tmp_path / "workers")
    service = TacticsService(lambda: backend, {"slow-exit": profile})
    try:
        connect = await service.call(
            "connect_device", {"device_profile": "slow-exit", "request_id": "connect"}
        )
        await asyncio.wait_for(service.tasks[connect["operation_id"]], 5)
        ref = {"session_id": connect["session_id"]}
        assert (await service.call("get_session_status", ref))["connected"]

        close = await service.call("disconnect_device", ref)
        await asyncio.wait_for(service.tasks[close["operation_id"]], 5)
        receipt = await service.call(
            "get_operation", {**ref, "operation_id": close["operation_id"]}
        )
        assert receipt["lifecycle"] == "completed" and receipt["result"]["status"] == "closed"
        assert backend.process is None and backend.exit_code == 0
    finally:
        await service.close()


async def test_battle_worker_copies_prepared_avatar_cache(tmp_path, monkeypatch):
    from maatactics.backends.maacore import backend as module

    monkeypatch.setattr(module, "worker_main", progress_worker)
    library = tmp_path / library_name()
    library.write_bytes(b"avatar cache IPC fixture")
    avatar = tmp_path / "cache/avatars/avatar.png"
    avatar.parent.mkdir(parents=True)
    avatar.write_bytes(b"local avatar")
    profile = {
        "runtime_root": str(tmp_path),
        "adb_path": sys.executable,
        "expected_sha256": hashlib.sha256(library.read_bytes()).hexdigest(),
        "expected_resource_sha256": "pinned resource fixture",
    }
    for _ in range(2):
        backend = MaaCoreBackend(tmp_path)
        try:
            assert (await backend.connect(profile))["avatar_seeded"]
        finally:
            await backend.close()
    copies = list(tmp_path.glob("worker-*/user-data/cache/avatars/avatar.png"))
    assert len(copies) == 2
    assert all(copy.read_bytes() == avatar.read_bytes() for copy in copies)


def startup_fault_worker(connection, _directory):
    initialize = connection.recv()
    connection.send(
        {"id": initialize["id"], "result": {"backend": "fault-fixture", "resource_profile": "full"}}
    )
    request = connection.recv()
    if request["command"] == "start_game":
        os._exit(23)


async def test_worker_exit_during_cold_start_leaves_queryable_failure(tmp_path, monkeypatch):
    from maatactics.backends.maacore import backend as module

    async def device_ready(_profile, _settings):
        return None

    async def game_already_running(_profile, _settings):
        return True

    monkeypatch.setattr(module, "worker_main", startup_fault_worker)
    monkeypatch.setattr(module, "wait_for_device", device_ready)
    monkeypatch.setattr(module, "open_game_client", game_already_running)
    library = tmp_path / library_name()
    library.write_bytes(b"startup IPC fixture")
    profile = {
        "runtime_root": str(tmp_path),
        "adb_path": sys.executable,
        "expected_sha256": hashlib.sha256(library.read_bytes()).hexdigest(),
        "startup": {"client_type": "Official"},
    }
    backend = MaaCoreBackend(tmp_path / "workers")
    service = TacticsService(lambda: backend, {"fault": profile}, limits_enabled=False)
    args = {"device_profile": "fault", "request_id": "wake"}
    try:
        receipt = await service.call("start_game", args)
        await asyncio.wait_for(service.tasks[receipt["operation_id"]], 6)
        ref = {"session_id": receipt["session_id"]}
        result = await service.call(
            "get_operation", {**ref, "operation_id": receipt["operation_id"]}
        )
        assert result["lifecycle"] == "failed" and result["error"]["code"] == "DEVICE_DISCONNECTED"
        assert result["error"]["effect_may_have_occurred"]
        assert await service.call("start_game", args) == result
        status = await service.call("get_session_status", ref)
        assert status["status"] == "faulted" and status["active_operation_id"] is None
        assert not status["connected"]
        assert backend.process is None and backend.exit_code == 23
        assert not backend.pending
    finally:
        await service.close()


def hybrid_fault_worker(connection, _directory):
    checkpoint = {
        "checkpoint_id": "1:1",
        "plan_revision": 1,
        "action_sequence": 0,
        "next_action_index": 0,
        "stage_name": "main_01-07",
        "context_valid": True,
    }
    state = {"state": "idle", "run_generation": 1, "checkpoint": checkpoint}
    while True:
        request = connection.recv()
        command = request["command"]
        if command == "execute_copilot":
            state["state"] = "running"
            continue  # Keep the run RPC outstanding while foreground commands are processed.
        if command == "hybrid_control":
            if request["arguments"]["kind"] == "resume":
                os._exit(23)
            state.update(state="paused", last_command={"id": 1, "ok": True})
            result = {"command_id": 1}
        elif command == "hybrid_state":
            result = state
        elif command == "initialize":
            result = {
                "backend": "fault-fixture",
                "battle_features": ["hybrid_control_v1"],
                "input_guard_version": 1,
            }
        else:
            result = {}
        connection.send({"id": request["id"], "result": result})


async def test_native_worker_death_during_resume_quarantines_checkpoint(tmp_path, monkeypatch):
    from maatactics.backends.maacore import backend as module
    from maatactics.domain import TacticsError

    monkeypatch.setattr(module, "worker_main", hybrid_fault_worker)
    library = tmp_path / library_name()
    library.write_bytes(b"hybrid IPC fixture")
    profile = {
        "runtime_root": str(tmp_path),
        "adb_path": sys.executable,
        "expected_sha256": hashlib.sha256(library.read_bytes()).hexdigest(),
    }
    backend = MaaCoreBackend(tmp_path / "workers")
    device = MockBackend()
    await device.connect({})
    device.in_battle = False
    execute = backend.execute_copilot

    async def start_exercise(document, formation, on_event, hybrid=False):
        device.in_battle = True
        return await execute(document, formation, on_event, hybrid=hybrid)

    monkeypatch.setattr(backend, "capture", device.capture)
    monkeypatch.setattr(backend, "observe", device.observe)
    monkeypatch.setattr(backend, "set_stage", device.set_stage)
    monkeypatch.setattr(backend, "validate_copilot", device.validate_copilot)
    monkeypatch.setattr(backend, "execute_copilot", start_exercise)
    monkeypatch.setattr(backend, "toggle_battle_pause", device.toggle_battle_pause)
    service = TacticsService(
        lambda: backend, {"fault": profile}, capture_interval=0, limits_enabled=False
    )

    async def finish(receipt):
        await asyncio.wait_for(service.tasks[receipt["operation_id"]], 6)
        return await service.call(
            "get_operation",
            {key: receipt[key] for key in ("session_id", "operation_id")},
        )

    try:
        receipt = await service.call(
            "connect_device", {"device_profile": "fault", "request_id": "connect"}
        )
        assert (await finish(receipt))["lifecycle"] == "completed"
        ref = {"session_id": receipt["session_id"], "epoch": 1}
        bound = await finish(
            await service.call(
                "set_stage", {**ref, "stage_name": "main_01-07", "request_id": "bind"}
            )
        )
        ref["epoch"] = bound["result"]["epoch"]
        loaded = await finish(
            await service.call(
                "load_copilot",
                {
                    **ref,
                    "request_id": "load",
                    "document": {"stage_name": "main_01-07", "actions": [{"type": "Output"}]},
                },
            )
        )
        shot = await service.call("get_screenshot", ref)
        run = await service.call(
            "start_copilot",
            {
                **ref,
                "request_id": "start",
                "copilot_id": loaded["result"]["copilot_id"],
                "expected_snapshot_id": shot["snapshot_id"],
                "hybrid": True,
            },
        )
        paused = await finish(
            await service.call(
                "pause_copilot", {**ref, "run_id": run["operation_id"], "request_id": "pause"}
            )
        )
        assert paused["lifecycle"] == "completed", paused
        ref["epoch"] = paused["result"]["epoch"]
        checkpoint = paused["result"]["hybrid"]["checkpoint"]
        shot = await service.call("get_screenshot", ref)
        lease = {
            **ref,
            "run_id": run["operation_id"],
            "request_id": "resume",
            "expected_snapshot_id": shot["snapshot_id"],
            **{
                key: checkpoint[key]
                for key in ("checkpoint_id", "plan_revision", "action_sequence")
            },
        }
        resumed = await finish(await service.call("resume_copilot", lease))
        assert resumed["lifecycle"] == "failed", resumed
        assert resumed["error"]["code"] == "DEVICE_DISCONNECTED"
        stopped = await finish(run)
        assert stopped["lifecycle"] == "failed", stopped
        assert stopped["error"]["code"] == "DEVICE_DISCONNECTED"
        session = await service.call("get_session_status", ref)
        assert session["status"] == "faulted" and not session["connected"]
        assert session["control_owner"] == "none" and session["active_operation_id"] is None
        assert not backend.pending
        with pytest.raises(TacticsError) as error:
            await service.call(
                "resume_copilot", {**lease, "request_id": "retry", "epoch": session["epoch"]}
            )
        assert error.value.code == "HYBRID_ENDED"
    finally:
        await service.close()


async def test_progress_frames_do_not_consume_rpc_completion(tmp_path, monkeypatch):
    from maatactics.backends.maacore import backend as module

    monkeypatch.setattr(module, "worker_main", progress_worker)
    library = tmp_path / library_name()
    library.write_bytes(b"IPC fixture")
    profile = {
        "runtime_root": str(tmp_path),
        "adb_path": sys.executable,
        "expected_sha256": hashlib.sha256(library.read_bytes()).hexdigest(),
    }
    backend = MaaCoreBackend(tmp_path / "workers")
    try:
        await backend.connect(profile)
        events = []
        result = await asyncio.wait_for(backend.execute_copilot({}, False, events.append), 3)
        assert len(events) == 1 and result["native_task_outcome"] == "completed"
        assert not backend.pending and not backend.progress_handlers
    finally:
        await backend.close()


async def test_hung_native_process_is_killed_and_session_quarantined(tmp_path, monkeypatch):
    from maatactics.backends.maacore import backend as module

    monkeypatch.setattr(module, "worker_main", hung_worker)
    library = tmp_path / library_name()
    library.write_bytes(b"process-lifecycle-fixture-not-a-real-dll")
    profile = {
        "runtime_root": str(tmp_path),
        "adb_path": sys.executable,
        "expected_sha256": hashlib.sha256(library.read_bytes()).hexdigest(),
        "address": "unused",
    }
    backend = MaaCoreBackend(tmp_path / "workers")
    service = TacticsService(lambda: backend, {"fault": profile}, limits_enabled=False)
    try:
        receipt = await service.call(
            "connect_device", {"device_profile": "fault", "request_id": "c"}
        )
        await service.tasks[receipt["operation_id"]]
        session = service.sessions[receipt["session_id"]]
        assert session.connected
        operation = await service.call(
            "set_stage",
            {
                "session_id": session.session_id,
                "epoch": 1,
                "request_id": "stage",
                "stage_name": "1-7",
            },
        )
        await asyncio.wait_for(service.tasks[operation["operation_id"]], 8)
        assert session.operations[operation["operation_id"]].lifecycle == "timed_out"
        assert session.status == "faulted" and not session.connected
        assert backend.process is None or not backend.process.is_alive()
    finally:
        await service.close()


async def test_unprobed_runtime_is_rejected_before_process_creation(tmp_path):
    backend = MaaCoreBackend(tmp_path)
    try:
        with pytest.raises(Exception, match="expected_sha256"):
            await backend.connect({"runtime_root": str(tmp_path)})
        assert backend.process is None
    finally:
        await backend.close()
