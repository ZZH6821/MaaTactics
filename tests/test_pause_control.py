import io

import pytest
from PIL import Image, ImageDraw
from test_service import ready, wait_operation

from maatactics.application import TacticsService
from maatactics.backends.mock import MockBackend
from maatactics.domain import TacticsError
from maatactics.observers.pause import observe_pause


async def test_pause_play_observation_is_passive_and_explicit():
    backend = MockBackend()
    await backend.connect({})
    running = observe_pause(await backend.capture())
    assert running["state"] == "running" and running["confidence"] is None
    await backend.toggle_battle_pause("running")
    paused = observe_pause(await backend.capture())
    assert paused["state"] == "paused"
    assert backend.pause_clicks == 1


async def test_ensure_pause_and_resume_are_idempotent():
    backend = MockBackend()
    service = TacticsService(
        lambda: backend, {"mock": {}}, capture_interval=0, limits_enabled=False
    )
    try:
        ref = await ready(service)
        for index, name in enumerate(
            ("pause_battle", "pause_battle", "resume_battle", "resume_battle")
        ):
            shot = await service.call("get_screenshot", ref)
            operation = await service.call(
                name,
                {
                    **ref,
                    "request_id": f"control-{index}",
                    "expected_snapshot_id": shot["snapshot_id"],
                },
            )
            result = await wait_operation(service, operation)
            assert result["lifecycle"] == "completed"
            assert result["game_effect"] == "verified"
            assert result["result"]["input_issued"] is (index in (0, 2))
        assert backend.pause_clicks == 2
        state = await service.call("get_battle_state", ref)
        assert state["fields"]["paused"]["value"] is False
    finally:
        await service.close()


async def test_unknown_ui_is_never_blindly_clicked():
    backend = MockBackend()
    service = TacticsService(
        lambda: backend, {"mock": {}}, capture_interval=0, limits_enabled=False
    )
    try:
        ref = await ready(service)
        buffer = io.BytesIO()
        Image.new("RGB", (1280, 720), "white").save(buffer, "PNG")

        async def unsupported():
            return buffer.getvalue()

        backend.capture = unsupported
        shot = await service.call("get_screenshot", ref)
        operation = await service.call(
            "pause_battle",
            {**ref, "request_id": "unknown-ui", "expected_snapshot_id": shot["snapshot_id"]},
        )
        result = await wait_operation(service, operation)
        assert result["lifecycle"] == "failed"
        assert result["error"]["code"] == "BATTLE_STATE_UNKNOWN"
        assert backend.pause_clicks == 0
    finally:
        await service.close()


async def test_pause_icon_lookalike_without_native_hud_is_refused():
    backend = MockBackend()
    service = TacticsService(
        lambda: backend, {"mock": {}}, capture_interval=0, limits_enabled=False
    )
    try:
        ref = await ready(service)
        image = Image.new("RGB", (1280, 720))
        draw = ImageDraw.Draw(image)
        draw.rectangle((680, 5, 689, 14), fill=(60, 180, 240))
        draw.rectangle((485, 5, 494, 14), fill=(230, 100, 40))
        draw.rectangle((1190, 40, 1194, 65), fill="white")
        draw.rectangle((1201, 40, 1205, 65), fill="white")
        buffer = io.BytesIO()
        image.save(buffer, "PNG")

        async def capture():
            return buffer.getvalue()

        backend.capture = capture
        frame = await service.call("get_screenshot", ref)
        assert frame["pause_observation"]["state"] == "running"
        assert frame["battle_input_state"] == "unknown"
        result = await wait_operation(
            service,
            await service.call(
                "pause_battle",
                {**ref, "request_id": "lookalike", "expected_snapshot_id": frame["snapshot_id"]},
            ),
        )
        assert result["error"]["code"] == "BATTLE_STATE_UNKNOWN"
        assert backend.pause_clicks == 0
    finally:
        await service.close()


async def test_pause_cannot_click_when_state_changes_before_worker_input():
    class ChangingStateBackend(MockBackend):
        async def toggle_battle_pause(self, expected_state):
            self.paused = True
            return await super().toggle_battle_pause(expected_state)

    backend = ChangingStateBackend()
    service = TacticsService(
        lambda: backend, {"mock": {}}, capture_interval=0, limits_enabled=False
    )
    try:
        ref = await ready(service)
        frame = await service.call("get_screenshot", ref)
        result = await wait_operation(
            service,
            await service.call(
                "pause_battle",
                {**ref, "request_id": "state-change", "expected_snapshot_id": frame["snapshot_id"]},
            ),
        )
        assert result["error"]["code"] == "BATTLE_STATE_UNKNOWN"
        assert backend.pause_clicks == 0
    finally:
        await service.close()


async def test_legacy_runtime_refuses_battle_input_but_allows_capture():
    class LegacyBackend(MockBackend):
        async def connect(self, profile):
            return {**await super().connect(profile), "input_guard_version": 0}

    backend = LegacyBackend()
    service = TacticsService(
        lambda: backend, {"mock": {}}, capture_interval=0, limits_enabled=False
    )
    try:
        ref = await ready(service)
        frame = await service.call("get_screenshot", ref)
        with pytest.raises(TacticsError) as error:
            await service.call(
                "pause_battle",
                {**ref, "request_id": "legacy", "expected_snapshot_id": frame["snapshot_id"]},
            )
        assert error.value.code == "INPUT_GUARD_UNAVAILABLE"
        assert backend.pause_clicks == 0
    finally:
        await service.close()


async def test_capture_failure_after_pause_reports_possible_game_effect():
    class CaptureFailureBackend(MockBackend):
        async def capture(self):
            if self.pause_clicks:
                raise TacticsError("DEVICE_DISCONNECTED", "Capture failed after click")
            return await super().capture()

    backend = CaptureFailureBackend()
    service = TacticsService(
        lambda: backend, {"mock": {}}, capture_interval=0, limits_enabled=False
    )
    try:
        ref = await ready(service)
        frame = await service.call("get_screenshot", ref)
        result = await wait_operation(
            service,
            await service.call(
                "pause_battle",
                {**ref, "request_id": "lost-view", "expected_snapshot_id": frame["snapshot_id"]},
            ),
        )
        assert result["error"]["code"] == "DEVICE_DISCONNECTED"
        assert result["error"]["effect_may_have_occurred"]
        assert backend.pause_clicks == 1
    finally:
        await service.close()


def test_wrong_aspect_and_nonbattle_images_are_unknown():
    for size in ((1280, 720), (1000, 1000)):
        buffer = io.BytesIO()
        Image.new("RGB", size, "black").save(buffer, "PNG")
        assert observe_pause(buffer.getvalue())["state"] == "unknown"


async def test_start_waits_for_transient_loading_frames_then_verifies_pause():
    class LoadingBackend(MockBackend):
        def __init__(self):
            super().__init__()
            self.in_battle = False
            self.started = False
            self.loading_frames = 2

        async def start_battle(self):
            self.started = True
            self.in_battle = True
            return {"native_task_outcome": "completed", "exercise_only": True}

        async def capture(self):
            if self.started and self.loading_frames:
                self.loading_frames -= 1
                buffer = io.BytesIO()
                Image.new("RGB", (1280, 720), "black").save(buffer, "PNG")
                return buffer.getvalue()
            return await super().capture()

    backend = LoadingBackend()
    service = TacticsService(
        lambda: backend, {"mock": {}}, capture_interval=0, limits_enabled=False
    )
    try:
        ref = await ready(service)
        shot = await service.call("get_screenshot", ref)
        operation = await service.call(
            "start_battle",
            {**ref, "request_id": "start-loading", "expected_snapshot_id": shot["snapshot_id"]},
        )
        result = await wait_operation(service, operation)
        assert result["lifecycle"] == "completed"
        assert result["result"]["start_issued"] and result["result"]["game_paused"]
        assert result["game_effect"] == "verified" and backend.pause_clicks == 1
    finally:
        await service.close()
