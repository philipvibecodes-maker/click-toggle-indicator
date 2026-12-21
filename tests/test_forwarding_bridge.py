"""Routing and loss-of-controller checks independent of physical hardware."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from evdev import AbsInfo, InputEvent, ecodes
from forwarding_bridge import Connection, Router, peer_uid, seed_position, serve
from settings import DEFAULTS


class RoutingTests(unittest.TestCase):
    def router(self, x=0, y=0, active=()):
        source, forward, keyboard = Mock(), Mock(), Mock()
        source.absinfo.side_effect = lambda code: AbsInfo(
            x if code == ecodes.ABS_X else y, 100, 1100, 0, 0, 10)
        source.active_keys.return_value = active
        return Router(source, forward, keyboard), forward, keyboard

    def click(self, router, value):
        router.event(InputEvent(0, 0, ecodes.EV_KEY, ecodes.BTN_LEFT, value))

    def test_regions_and_unchanged_axis_after_reconfigure(self):
        for boundary in (0.5, 25, 49.5, 50.5, 75, 99.5):
            for corner in (False, True):
                for x, y in ((100, 100), (600, 1000), (1000, 200), (1100, 1100)):
                    with self.subTest(boundary=boundary, corner=corner, x=x, y=y):
                        router, forward, keyboard = self.router(x, y)
                        settings = {**DEFAULTS, "boundary": boundary, "bottom_right_only": corner}
                        router.configure(settings)
                        right = (x - 100) / 10 > boundary and (not corner or y > 950)
                        key = ecodes.KEY_F19 if right else ecodes.KEY_F24
                        for _ in range(2):
                            self.click(router, 1)
                            self.click(router, 0)
                            router.configure(None)
                            router.configure(settings)
                        self.assertEqual(keyboard.write.call_args_list,
                                         [((ecodes.EV_KEY, key, value),)
                                          for value in (1, 0, 1, 0)])
                        forward.write.assert_not_called()

    def test_passthrough_and_taps(self):
        router, forward, keyboard = self.router()
        for value in (1, 0):
            self.click(router, value)
        self.assertEqual(forward.write.call_args_list,
                         [((ecodes.EV_KEY, ecodes.BTN_LEFT, value),) for value in (1, 0)])
        forward.syn.assert_not_called()
        keyboard.write.assert_not_called()
        router.configure(DEFAULTS)
        for kind, code, value in ((3, 0, 700), (1, ecodes.BTN_TOUCH, 1), (0, 0, 0),
                                 (1, ecodes.BTN_TOUCH, 0), (0, 0, 0)):
            event = InputEvent(0, 0, kind, code, value)
            router.event(event)
            self.assertEqual(forward.write_event.call_args.args, (event,))
        keyboard.write.assert_not_called()

    def test_disable_or_reconfigure_during_a_press_consumes_its_tail(self):
        router, forward, keyboard = self.router(1000, 1000)
        router.configure(DEFAULTS)
        self.click(router, 1)
        router.configure(None)
        self.click(router, 0)
        keyboard.write.assert_any_call(ecodes.EV_KEY, ecodes.KEY_F19, 0)
        forward.write.assert_not_called()
        self.click(router, 1)  # native press
        router.configure(DEFAULTS)
        self.click(router, 0)
        self.assertEqual(forward.write.call_args_list,
                         [((ecodes.EV_KEY, ecodes.BTN_LEFT, value),) for value in (1, 0)])
        self.assertEqual(keyboard.write.call_count, 2)
        self.click(router, 1)
        # Moving across the boundary never changes a press's release destination.
        router.event(InputEvent(0, 0, ecodes.EV_ABS, ecodes.ABS_X, 100))
        self.click(router, 0)
        self.assertEqual(keyboard.write.call_args.args, (ecodes.EV_KEY, ecodes.KEY_F19, 0))

    def test_overflow_fails_instead_of_forwarding_incomplete_contact_state(self):
        router, _, _ = self.router()
        with self.assertRaisesRegex(RuntimeError, "overflow"):
            router.event(InputEvent(0, 0, ecodes.EV_SYN, ecodes.SYN_DROPPED, 0))

    def test_control_socket_reports_real_uid(self):
        left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with left, right:
            self.assertEqual(peer_uid(left), os.getuid())

    def test_split_switch_uses_shared_position_but_preserves_native_destination(self):
        router, contact, keyboard = self.router(1000, 1000)
        switch = Mock()
        for value in (1, 0):
            router.event(InputEvent(0, 0, ecodes.EV_KEY, ecodes.BTN_LEFT, value), switch)
        self.assertEqual(switch.write.call_count, 2)
        contact.write.assert_not_called()
        router.configure(DEFAULTS)
        for value in (1, 0):
            router.event(InputEvent(0, 0, ecodes.EV_KEY, ecodes.BTN_LEFT, value), switch)
        keyboard.write.assert_any_call(ecodes.EV_KEY, ecodes.KEY_F19, 1)
        keyboard.write.assert_any_call(ecodes.EV_KEY, ecodes.KEY_F19, 0)

    def test_duplicate_switch_nodes_release_only_after_both_release(self):
        router, _, keyboard = self.router(1000, 1000)
        router.configure(DEFAULTS)
        for source_id, value in ((1, 1), (2, 1), (1, 0)):
            router.event(InputEvent(0, 0, ecodes.EV_KEY, ecodes.BTN_LEFT, value), source_id=source_id)
        self.assertEqual(keyboard.write.call_count, 1)
        self.assertTrue(router.physical_down)
        router.event(InputEvent(0, 0, ecodes.EV_KEY, ecodes.BTN_LEFT, 0), source_id=2)
        self.assertEqual(keyboard.write.call_count, 2)
        self.assertFalse(router.physical_down)

    def test_seed_reads_current_absolute_and_all_multitouch_slots(self):
        source, forward = Mock(), Mock()
        source.fd = 10
        axes = {ecodes.ABS_X: AbsInfo(345, 0, 1000, 0, 0, 10),
                ecodes.ABS_MT_SLOT: AbsInfo(1, 0, 1, 0, 0, 0),
                ecodes.ABS_MT_POSITION_X: AbsInfo(678, 0, 1000, 0, 0, 10),
                ecodes.ABS_MT_TRACKING_ID: AbsInfo(-1, 0, 65535, 0, 0, 0)}
        source.capabilities.return_value = {ecodes.EV_ABS: list(axes.items())}
        source.absinfo.side_effect = axes.__getitem__

        def ioctl(_fd, _request, buffer, _mutate):
            values = [123, 678] if buffer[0] == ecodes.ABS_MT_POSITION_X else [-1, -1]
            buffer[1], buffer[2] = values

        with patch("forwarding_bridge.fcntl.ioctl", side_effect=ioctl) as query:
            seed_position(source, forward)
        self.assertEqual(query.call_count, 2)
        for code, value in ((ecodes.ABS_X, 345), (ecodes.ABS_MT_SLOT, 0),
                            (ecodes.ABS_MT_POSITION_X, 123), (ecodes.ABS_MT_SLOT, 1),
                            (ecodes.ABS_MT_POSITION_X, 678), (ecodes.ABS_MT_TRACKING_ID, -1)):
            forward.write.assert_any_call(ecodes.EV_ABS, code, value)
        forward.syn.assert_called_once()


@unittest.skipIf(os.getuid() == 0, "The forwarding bridge requires a desktop user")
class DesktopSwitchTests(unittest.TestCase):
    def test_inactive_login_cannot_open_touchpad(self):
        with patch("forwarding_bridge.DesktopSession") as session, \
                patch("forwarding_bridge.open_touchpads") as open_touchpads:
            session.return_value.active.return_value = False
            with self.assertRaisesRegex(RuntimeError, "active desktop login"):
                serve(os.getuid(), "inactive test login")
            open_touchpads.assert_not_called()

    def test_switch_releases_grab_with_or_without_a_launcher(self):
        for launcher_running in (True, False):
            with self.subTest(launcher_running=launcher_running), ExitStack() as stack:
                session_read, session_write = os.pipe()
                source_read, source_write = os.pipe()
                for fd in (session_read, session_write, source_read, source_write):
                    stack.callback(os.close, fd)
                session = stack.enter_context(patch("forwarding_bridge.DesktopSession")).return_value
                session.id = b"test-login"
                session.fd = session_read
                session.active.return_value = True
                session.lost_foreground.side_effect = lambda: bool(os.read(session_read, 1))
                source = Mock(fd=source_read)
                source.name = "Test touchpad"
                source.fileno.return_value = source_read
                source.capabilities.return_value = {ecodes.EV_ABS: []}
                source.active_keys.return_value = []
                source.read_one.return_value = None
                stack.enter_context(patch("forwarding_bridge.open_touchpads", return_value=([source], source)))
                uinput = stack.enter_context(patch("forwarding_bridge.UInput"))
                uinput.return_value.__enter__.return_value.name = "Test clone"
                stack.enter_context(patch("forwarding_bridge.signal.signal"))

                key = f"session-switch-test-{os.getpid()}"
                with ThreadPoolExecutor() as worker:
                    bridge = worker.submit(serve, os.getuid(), key)
                    controller = None
                    try:
                        deadline = time.monotonic() + 3
                        while True:
                            try:
                                controller = Connection(key)
                                break
                            except ConnectionRefusedError:
                                if bridge.done() or time.monotonic() >= deadline:
                                    raise
                                time.sleep(0.01)
                        controller.request("enable", settings=DEFAULTS)
                        self.assertTrue(controller.request("status")["grabbed"])
                        if not launcher_running:
                            controller.close()
                            with closing(Connection(key)) as probe:
                                status = probe.request("status")
                                self.assertFalse(status["enabled"])
                                self.assertTrue(status["grabbed"])
                        os.write(session_write, b"1")
                        bridge.result(timeout=3)
                    finally:
                        if controller is not None:
                            controller.close()
                        if not bridge.done():
                            with closing(Connection(key)) as probe:
                                probe.request("shutdown")
                source.ungrab.assert_called_once()
                source.close.assert_called_once()
                self.assertEqual(uinput.return_value.__exit__.call_count, 2)
                with self.assertRaises(ConnectionRefusedError):
                    Connection(key)


class LauncherLossTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("CTI_TEST_PRIVATE_DISPLAY") == "1",
                         "Runs on the integration test's private Xvfb")
    def test_lifetime_pipe_loss_releases_held_button(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from e2e_support import X11, wait_for_button
        root = Path(__file__).resolve().parents[1]
        ready_read, ready_write = os.pipe()
        lifetime_read, lifetime_write = os.pipe()
        x11 = X11()
        child = subprocess.Popen([str(root / "click-toggle-indicator"), "--toggle-keycode", "202"],
                                 env={**os.environ, "CLICK_TOGGLE_READY_FD": str(ready_write),
                                      "CLICK_TOGGLE_LIFETIME_FD": str(lifetime_read)},
                                 pass_fds=(ready_write, lifetime_read))
        os.close(ready_write)
        os.close(lifetime_read)
        try:
            self.assertEqual(os.read(ready_read, 1), b"1")
            subprocess.run(["xdotool", "key", "202"], check=True)
            wait_for_button(x11, 1, True, [child])
            os.close(lifetime_write)
            lifetime_write = None
            self.assertEqual(child.wait(timeout=3), 0)
            self.assertFalse(x11.button_down(1))
        finally:
            if lifetime_write is not None:
                os.close(lifetime_write)
            os.close(ready_read)
            if child.poll() is None:
                child.terminate()
            child.wait()
            x11.close()


if __name__ == "__main__":
    unittest.main()
