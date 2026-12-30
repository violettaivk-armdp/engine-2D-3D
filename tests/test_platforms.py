"""Platform contracts mirrored from the TrueViolet platform subsystem."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core.input import InputSnapshot
from core.platforms import (
    ANDROID_PROFILE,
    WINDOWS_PROFILE,
    OTHER_PROFILE,
    configure_graphics_environment,
    detect_platform,
)
from core.platforms.frame_diagnostics import FrameDiagnostics
from core.platforms.pygame_host import _load_gl_api
from core.platforms.host_api import (
    FrameInput,
    HostConfig,
    compute_cover_display,
    create_application_host,
    register_application_host_adapter,
    unregister_application_host_adapter,
)


class PlatformContractsTests(unittest.TestCase):
    def test_platform_override_selects_profiles(self):
        with patch.dict(os.environ, {"TRUEVIOLET_PLATFORM": "android"}):
            self.assertEqual(detect_platform(), ANDROID_PROFILE)
        with patch.dict(os.environ, {"TRUEVIOLET_PLATFORM": "windows"}):
            self.assertEqual(detect_platform(), WINDOWS_PROFILE)

    def test_android_selects_egl_without_overriding_explicit_backend(self):
        with patch.dict(os.environ, {}, clear=True):
            configure_graphics_environment(ANDROID_PROFILE)
            self.assertEqual(os.environ["PYOPENGL_PLATFORM"], "egl")
        with patch.dict(os.environ, {"PYOPENGL_PLATFORM": "custom"}):
            configure_graphics_environment(ANDROID_PROFILE)
            self.assertEqual(os.environ["PYOPENGL_PLATFORM"], "custom")

    def test_android_uses_gles3_bindings(self):
        sentinel = object()
        with patch("core.platforms.pygame_host.importlib.import_module", return_value=sentinel) as load:
            self.assertIs(_load_gl_api(ANDROID_PROFILE), sentinel)
        load.assert_called_once_with("OpenGL.GLES3")

    def test_android_falls_back_to_previous_gl_binding_when_gles3_is_missing(self):
        sentinel = object()
        missing_gles3 = ModuleNotFoundError("missing GLES3", name="OpenGL.GLES3")
        with patch(
            "core.platforms.pygame_host.importlib.import_module",
            side_effect=(missing_gles3, sentinel),
        ) as load:
            with self.assertWarns(RuntimeWarning):
                self.assertIs(_load_gl_api(ANDROID_PROFILE), sentinel)
        self.assertEqual(
            [call.args[0] for call in load.call_args_list],
            ["OpenGL.GLES3", "OpenGL.GL"],
        )

    def test_windows_keeps_desktop_gl_bindings(self):
        sentinel = object()
        with patch("core.platforms.pygame_host.importlib.import_module", return_value=sentinel) as load:
            self.assertIs(_load_gl_api(WINDOWS_PROFILE), sentinel)
        load.assert_called_once_with("OpenGL.GL")

    def test_late_backend_configuration_does_not_claim_to_switch_loaded_pyopengl(self):
        with patch.dict(os.environ, {}, clear=True), patch.dict("sys.modules", {"OpenGL": object()}):
            with self.assertWarns(RuntimeWarning):
                configure_graphics_environment(ANDROID_PROFILE)
            self.assertNotIn("PYOPENGL_PLATFORM", os.environ)

    def test_cover_mapping_preserves_uniform_scale(self):
        display = compute_cover_display(1920, 1080, 960, 640)
        self.assertEqual(display.orientation, "landscape")
        self.assertEqual(display.physical_size, (1920, 1080))
        self.assertAlmostEqual(display.scale * display.logical_width, 1920, delta=1)

    def test_cover_display_preserves_android_safe_area_metrics(self):
        display = compute_cover_display(
            1080, 2400, 960, 640, dpi=320,
            safe_area=(0, 72, 0, 96),
        )
        self.assertEqual(display.safe_area, (0.0, 72.0, 0.0, 96.0))
        self.assertEqual(display.dpi, 320)

    def test_input_snapshot_is_immutable_and_validated(self):
        snapshot = InputSnapshot({"a"}, {1}, {"move_x": 0.5})
        self.assertIn("a", snapshot.keys_down)
        with self.assertRaises(TypeError):
            snapshot.axes["move_x"] = 0.0
        with self.assertRaises(ValueError):
            InputSnapshot(axes={"move_x": 2.0})

    def test_frame_input_fingers_are_immutable_and_detached(self):
        fingers = {7: (12.0, 34.0)}
        frame = FrameInput(
            snapshot=InputSnapshot(),
            display=compute_cover_display(640, 480, 640, 480),
            fingers=fingers,
        )

        fingers[8] = (56.0, 78.0)
        self.assertEqual(dict(frame.fingers), {7: (12.0, 34.0)})
        with self.assertRaises(TypeError):
            frame.fingers.clear()
        with self.assertRaises(TypeError):
            frame.fingers[9] = (90.0, 10.0)


    def test_focus_loss_cancels_all_active_pointers(self):
        host = create_application_host(profile=WINDOWS_PROFILE)
        host._started = True
        host._pg = SimpleNamespace(
            QUIT=1, VIDEORESIZE=2, KEYDOWN=3, KEYUP=4,
            MOUSEMOTION=5, MOUSEBUTTONDOWN=6, MOUSEBUTTONUP=7,
            FINGERDOWN=8, FINGERMOTION=9, FINGERUP=10,
            WINDOWFOCUSLOST=11, APP_WILLENTERBACKGROUND=12,
            APP_DIDENTERFOREGROUND=13,
            event=SimpleNamespace(get=lambda: [SimpleNamespace(type=11)]),
        )
        host._fingers = {21: (10.0, 20.0), 22: (30.0, 40.0)}
        host._mouse_buttons = {1, 3}
        host._sync_size_from_surface = lambda: False
        frame = host.poll()

        self.assertEqual(
            [(p.pointer_id, p.phase, p.button) for p in frame.pointers],
            [(21, "cancel", 0), (22, "cancel", 0), (-1, "cancel", 1), (-1, "cancel", 3)],
        )
        self.assertEqual(frame.fingers_released, frozenset({21, 22}))
        self.assertEqual(dict(frame.fingers), {})
        self.assertTrue(frame.focus_lost)
        self.assertFalse(frame.snapshot.mouse_buttons_down)

    def test_multiple_touch_edges_are_preserved_in_event_order(self):
        host = create_application_host(profile=WINDOWS_PROFILE)
        host._started = True
        events = [
            SimpleNamespace(type=8, finger_id=4, x=0.1, y=0.2),
            SimpleNamespace(type=9, finger_id=4, x=0.3, y=0.4),
            SimpleNamespace(type=8, finger_id=5, x=0.5, y=0.6),
            SimpleNamespace(type=10, finger_id=4, x=0.3, y=0.4),
            SimpleNamespace(type=10, finger_id=5, x=0.5, y=0.6),
        ]
        host._pg = SimpleNamespace(
            QUIT=1, VIDEORESIZE=2, KEYDOWN=3, KEYUP=4,
            MOUSEMOTION=5, MOUSEBUTTONDOWN=6, MOUSEBUTTONUP=7,
            FINGERDOWN=8, FINGERMOTION=9, FINGERUP=10,
            WINDOWFOCUSLOST=11, APP_WILLENTERBACKGROUND=12,
            APP_DIDENTERFOREGROUND=13,
            event=SimpleNamespace(get=lambda: events),
        )
        host._sync_size_from_surface = lambda: False
        host._normalized_to_logical = lambda x, y: (x * 100.0, y * 100.0)
        frame = host.poll()

        self.assertEqual(
            [(p.pointer_id, p.phase) for p in frame.pointers],
            [(4, "down"), (4, "move"), (5, "down"), (4, "up"), (5, "up")],
        )
        self.assertEqual(frame.fingers_pressed, frozenset({4, 5}))
        self.assertEqual(frame.fingers_released, frozenset({4, 5}))
        self.assertEqual(dict(frame.fingers), {})

    def test_orphan_touch_motion_and_release_are_ignored(self):
        host = create_application_host(profile=WINDOWS_PROFILE)
        host._started = True
        events = [
            SimpleNamespace(type=9, finger_id=99, x=0.2, y=0.3),
            SimpleNamespace(type=10, finger_id=99, x=0.2, y=0.3),
        ]
        host._pg = SimpleNamespace(
            QUIT=1, VIDEORESIZE=2, KEYDOWN=3, KEYUP=4,
            MOUSEMOTION=5, MOUSEBUTTONDOWN=6, MOUSEBUTTONUP=7,
            FINGERDOWN=8, FINGERMOTION=9, FINGERUP=10,
            WINDOWFOCUSLOST=11, APP_WILLENTERBACKGROUND=12,
            APP_DIDENTERFOREGROUND=13,
            event=SimpleNamespace(get=lambda: events),
        )
        host._sync_size_from_surface = lambda: False
        frame = host.poll()

        self.assertEqual(frame.pointers, ())
        self.assertEqual(frame.fingers_released, frozenset())
        self.assertEqual(dict(frame.fingers), {})

    def test_shutdown_then_start_reinitializes_host_state(self):
        host = create_application_host(profile=WINDOWS_PROFILE)
        old_pygame = SimpleNamespace(quit=lambda: None)
        host._pg = old_pygame
        host._started = True
        host._keys.add("space")
        host._mouse_buttons.add(1)
        host._fingers[7] = (12.0, 34.0)
        host._suspended = True
        host._resize_pending = True
        host._quit = True
        host._viewport = object()
        host.shutdown()

        fake_opengl = SimpleNamespace(ERROR_CHECKING=True)
        fake_pygame = SimpleNamespace(quit=lambda: None)
        with (
            patch.dict("sys.modules", {"OpenGL": fake_opengl, "pygame": fake_pygame}),
            patch("core.platforms.pygame_host.configure_graphics_environment"),
            patch("core.platforms.pygame_host._load_gl_api", return_value=object()),
            patch.object(host, "_open_window") as open_window,
            patch.object(host, "_refresh_display"),
        ):
            host.start()

        open_window.assert_called_once_with()
        self.assertTrue(host.running)
        self.assertFalse(host._closed)
        self.assertFalse(host._quit)
        self.assertFalse(host._suspended)
        self.assertFalse(host._resize_pending)
        self.assertEqual(host._keys, set())
        self.assertEqual(host._mouse_buttons, set())
        self.assertEqual(host._fingers, {})
        self.assertEqual(
            (host._mouse_x, host._mouse_y),
            (host.config.design_width * 0.5, host.config.design_height * 0.5),
        )
        self.assertIsNone(host._viewport)

    def test_repeated_start_while_running_is_idempotent(self):
        host = create_application_host(profile=WINDOWS_PROFILE)
        host._started = True
        with patch("core.platforms.pygame_host.configure_graphics_environment") as configure:
            host.start()
        configure.assert_not_called()
        self.assertTrue(host.running)

    def test_host_factory_forwards_custom_gl_loader(self):
        loader = lambda: object()
        with patch("core.platforms.pygame_host.PygameApplicationHost") as host_type:
            sentinel = object()
            host_type.return_value = sentinel
            result = create_application_host(profile=ANDROID_PROFILE, gl_loader=loader)

        self.assertIs(result, sentinel)
        host_type.assert_called_once_with(
            config=None,
            profile=ANDROID_PROFILE,
            gl_loader=loader,
        )

    def test_host_factory_is_lazy(self):
        host = create_application_host(HostConfig(title="test"), WINDOWS_PROFILE)
        self.assertFalse(host.running)
        self.assertEqual(host.config.title, "test")

    def test_unsupported_profile_is_rejected_without_adapter(self):
        with self.assertRaisesRegex(RuntimeError, "not supported"):
            create_application_host(profile=OTHER_PROFILE)

    def test_registered_adapter_can_handle_unsupported_profile(self):
        sentinel = object()
        factory = lambda **kwargs: sentinel
        register_application_host_adapter(OTHER_PROFILE, factory)
        try:
            self.assertIs(create_application_host(profile=OTHER_PROFILE), sentinel)
        finally:
            self.assertTrue(unregister_application_host_adapter(OTHER_PROFILE))

    def test_supported_profile_cannot_be_overridden_by_custom_adapter(self):
        with self.assertRaisesRegex(ValueError, "only be registered"):
            register_application_host_adapter(WINDOWS_PROFILE, lambda **kwargs: None)

    def test_frame_diagnostics_are_opt_in(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frames.jsonl"
            with patch.dict(os.environ, {}, clear=True):
                diagnostics = FrameDiagnostics(
                    SimpleNamespace(name="windows", graphics_api="opengl"),
                    object(),
                    path,
                )
                self.assertFalse(diagnostics.enabled)
                diagnostics.close()
            self.assertFalse(path.exists())

    def test_frame_diagnostics_environment_override_records_frames(self):
        class FakeGL:
            GL_VENDOR = 1
            GL_RENDERER = 2
            GL_VERSION = 3

            def glGetString(self, key):
                return {1: b"vendor", 2: b"renderer", 3: b"OpenGL 3.3"}[key]

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frames.jsonl"
            with patch.dict(os.environ, {"TRUEVIOLET_FRAME_DIAGNOSTICS": "1"}):
                diagnostics = FrameDiagnostics(
                    SimpleNamespace(name="windows", graphics_api="opengl"),
                    FakeGL(),
                    path,
                )
                diagnostics.begin_frame(1, 1 / 60)
                diagnostics.phase("render", 1_000_000)
                diagnostics.end_frame(2_000_000, 3_000_000)
                diagnostics.close()
            records = path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(records), 2)
            self.assertIn('"event":"frame"', records[1])


if __name__ == "__main__":
    unittest.main()
