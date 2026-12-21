#!/usr/bin/python3
"""Persistent touchpad forwarding, with a connection-scoped toggle mode.

Only device creation/opening needs privilege. The event loop and its private
control socket run as the desktop user. Losing the controller restores native
clicks. Losing the foreground desktop releases the physical device.
"""

import argparse
import array
import contextlib
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import selectors
import signal
import socket
import struct
import subprocess
import sys
import time

from evdev import InputDevice, UInput, ecodes

from settings import validate_settings

MAX_MESSAGE = 8192


def address(uid, key):
    digest = hashlib.sha256(key.encode()).hexdigest()[:32]
    return f"\0click-toggle-indicator-v1-{uid}-{digest}"


def peer_uid(connection):
    return struct.unpack("3i", connection.getsockopt(
        socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))[1]


class DesktopSession:
    """Watch the user's graphical login, including when launched by a user service."""

    def __init__(self, uid, stack):
        self.login = ctypes.CDLL("libsystemd.so.0")
        self.free = ctypes.CDLL(None).free
        self.free.argtypes = (ctypes.c_void_p,)
        self.free.restype = None
        self.monitor = ctypes.c_void_p()
        if self.login.sd_login_monitor_new(b"session", ctypes.byref(self.monitor)) < 0:
            raise RuntimeError("Could not watch desktop sessions through systemd-logind")
        self.login.sd_login_monitor_unref.restype = ctypes.c_void_p
        stack.callback(self.login.sd_login_monitor_unref, self.monitor)
        self.fd = self.login.sd_login_monitor_get_fd(self.monitor)
        if self.fd < 0:
            raise RuntimeError("Could not watch desktop session changes")

        self.id = self.login_string(self.login.sd_uid_get_display, ctypes.c_uint(uid))
        if self.id is None:
            raise RuntimeError("No graphical login found for the forwarding bridge")
        if self.login_string(self.login.sd_session_get_seat, self.id) is None:
            raise RuntimeError("The graphical login does not own a local seat")

    def login_string(self, query, argument):
        result = ctypes.c_char_p()
        if query(argument, ctypes.byref(result)) < 0:
            return None
        try:
            return result.value
        finally:
            self.free(result)

    def active(self):
        return self.login_string(self.login.sd_session_get_state, self.id) == b"active"

    def lost_foreground(self):
        # Flush before checking state so a concurrent update stays observable.
        return self.login.sd_login_monitor_flush(self.monitor) < 0 or not self.active()


class Router:
    """Keep one press's destination stable across position/mode changes."""

    def __init__(self, source, forward, keyboard, sources=None):
        self.source, self.forward, self.keyboard = source, forward, keyboard
        self.axes = {code: source.absinfo(code) for code in (ecodes.ABS_X, ecodes.ABS_Y)}
        self.position = {code: info.value for code, info in self.axes.items()}
        self.settings = None
        self.destination = None
        self.pressed_sources = ({device.fd for device in sources
                                 if ecodes.BTN_LEFT in device.active_keys()} if sources is not None
                                else ({0} if ecodes.BTN_LEFT in source.active_keys() else set()))
        self.physical_down = bool(self.pressed_sources)
        # A contact already down at initial grab must finish before routing clicks.
        self.suppress_click = self.physical_down

    def configure(self, settings):
        # Release the old destination now, and consume any remaining physical
        # release. Never turn half a mechanical click into a new toggle/native drag.
        self.release()
        self.suppress_click = self.physical_down
        self.settings = None if settings is None else validate_settings(settings)

    def release(self, sync=True):
        if self.destination is not None:
            output, code = self.destination
            output.write(ecodes.EV_KEY, code, 0)
            if sync or output is self.keyboard:
                output.syn()
            self.destination = None

    def right_region(self):
        def percent(code):
            info = self.axes[code]
            return 100 * (self.position[code] - info.min) / (info.max - info.min)
        return (percent(ecodes.ABS_X) > self.settings["boundary"]
                and (not self.settings["bottom_right_only"]
                     or percent(ecodes.ABS_Y) > self.settings["corner_top"]))

    def event(self, event, forward=None, source_id=0):
        forward = self.forward if forward is None else forward
        if event.type == ecodes.EV_SYN and event.code == ecodes.SYN_DROPPED:
            # Continuing with incomplete multitouch/key state could strand a
            # contact. Exit and release the grab so the physical device recovers.
            raise RuntimeError("Touchpad event queue overflow; restart the bridge")
        if event.type == ecodes.EV_ABS and event.code in self.position:
            self.position[event.code] = event.value
        if event.type == ecodes.EV_KEY and event.code == ecodes.BTN_LEFT:
            if event.value == 2:
                return
            if event.value:
                self.pressed_sources.add(source_id)
            else:
                self.pressed_sources.discard(source_id)
            self.physical_down = bool(self.pressed_sources)
            if not event.value:
                if not self.physical_down:
                    self.release(sync=self.destination is not None and self.destination[0] is not forward)
                    self.suppress_click = False
            elif not self.suppress_click and self.destination is None:
                if self.settings is None:
                    self.destination = (forward, ecodes.BTN_LEFT)
                else:
                    self.destination = (self.keyboard,
                                        ecodes.KEY_F19 if self.right_region() else ecodes.KEY_F24)
                output, code = self.destination
                output.write(ecodes.EV_KEY, code, 1)
                # Native events retain their original SYN_REPORT boundaries;
                # trigger keys are on a separate device and need their own sync.
                if output is self.keyboard:
                    output.syn()
            return
        forward.write_event(event)


def open_touchpads(key):
    from inputremapper.groups import groups
    group = groups.find(key=key)
    if group is None:
        raise RuntimeError(f"Selected touchpad {key!r} is no longer connected; run ./setup.sh")
    sources, positions = [], []
    for path in group.paths:
        device = InputDevice(path)
        caps = device.capabilities(absinfo=False)
        keys = set(caps.get(ecodes.EV_KEY, []))
        is_position = (ecodes.BTN_TOUCH in keys and
                       {ecodes.ABS_X, ecodes.ABS_Y} <= set(caps.get(ecodes.EV_ABS, [])))
        if is_position or ecodes.BTN_LEFT in keys:
            sources.append(device)
            if is_position:
                positions.append(device)
        else:
            device.close()
    if len(positions) != 1 or not any(ecodes.BTN_LEFT in device.capabilities(
            absinfo=False).get(ecodes.EV_KEY, []) for device in sources):
        for device in sources:
            device.close()
        raise RuntimeError("Expected one touchpad position node and a mechanical switch in its group")
    return sources, positions[0]


def seed_position(source, forward):
    """Seed unchanged axes, including all slots of a type-B multitouch pad."""
    axes = dict(source.capabilities().get(ecodes.EV_ABS, []))
    for code in axes:
        if code < ecodes.ABS_MT_SLOT:
            forward.write(ecodes.EV_ABS, code, source.absinfo(code).value)
    if ecodes.ABS_MT_SLOT in axes:
        slots = source.absinfo(ecodes.ABS_MT_SLOT)
        count = slots.max + 1
        values = {}
        for code in axes:
            if code > ecodes.ABS_MT_SLOT:
                buffer = array.array("i", [code] + [0] * count)
                # EVIOCGMTSLOTS(len), from linux/input.h: the first int is the
                # requested MT axis; subsequent ints hold each slot's value.
                request = 0x80000000 | (len(buffer) * buffer.itemsize << 16) | (ord("E") << 8) | 0x0a
                fcntl.ioctl(source.fd, request, buffer, True)
                values[code] = buffer[1:]
        for slot in range(count):
            forward.write(ecodes.EV_ABS, ecodes.ABS_MT_SLOT, slot)
            for code, per_slot in values.items():
                forward.write(ecodes.EV_ABS, code, per_slot[slot])
        forward.write(ecodes.EV_ABS, ecodes.ABS_MT_SLOT, slots.value)
    forward.syn()


def serve(uid, key):
    if os.getuid() == 0:
        if int(os.environ.get("PKEXEC_UID", uid)) != uid or uid == 0:
            raise RuntimeError("The bridge must belong to the invoking desktop user")
    elif os.getuid() != uid:
        raise RuntimeError("Cannot serve a different user")
    with contextlib.ExitStack() as stack:
        session = DesktopSession(uid, stack)
        if not session.active():
            raise RuntimeError("Start the forwarding bridge from the active desktop login")
        listener = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET))
        # Bind before creating devices: concurrent first starts cannot create
        # competing clones. The kernel removes this abstract socket on exit.
        listener.bind(address(uid, key))
        sources, position_source = open_touchpads(key)
        for source in sources:
            stack.callback(source.close)
        forwards = {}
        for index, source in enumerate(sources):
            capabilities = source.capabilities()
            capabilities.pop(ecodes.EV_SYN, None)
            capabilities.pop(ecodes.EV_FF, None)
            forwards[source.fd] = stack.enter_context(UInput(
                capabilities, name=f"CTI {source.name[:55]} forwarded",
                vendor=source.info.vendor, product=source.info.product,
                version=source.info.version, bustype=source.info.bustype,
                input_props=source.input_props(),
                phys=f"click-toggle-indicator/forwarded{index}"))
        forward = forwards[position_source.fd]
        keyboard = stack.enter_context(UInput(
            {ecodes.EV_KEY: [ecodes.KEY_F19, ecodes.KEY_F24]},
            name="CTI toggle triggers", phys="click-toggle-indicator/triggers"))
        # Open everything before dropping privileges, including the read node
        # for the virtual device (python-evdev opens it in the constructor).
        if os.getuid() == 0:
            account = pwd.getpwuid(uid)
            os.setgroups([])
            os.setgid(account.pw_gid)
            os.setuid(uid)
        # SO_PEERCRED captures the listener's credentials at listen(), so this
        # must happen after dropping root, not just before accept().
        listener.listen(4)
        router = Router(position_source, forward, keyboard, sources)
        grabbed = []
        owner = None
        running = True

        def stop(_signum, _frame):
            nonlocal running
            running = False

        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(signum, stop)
        selector = stack.enter_context(selectors.DefaultSelector())
        selector.register(session.fd, selectors.EVENT_READ)
        selector.register(listener, selectors.EVENT_READ)
        for source in sources:
            selector.register(source, selectors.EVENT_READ)
        clients = set()

        def disconnect(client):
            nonlocal owner
            if client is owner:
                router.configure(None)
                owner = None
            selector.unregister(client)
            clients.remove(client)
            client.close()

        def grab_if_idle():
            nonlocal router, running
            if not running or grabbed or owner is None or any(source.active_keys() for source in sources):
                return
            if not session.active():
                running = False
                return
            # First handoff waits for lifted contacts, while the original pad
            # still works. Warm changes never release or retake these grabs.
            for source in sources:
                source.grab()
                grabbed.append(source)
            for source in sources:
                while source.read_one() is not None:
                    pass
            settings = router.settings
            router = Router(position_source, forward, keyboard, sources)
            router.configure(settings)
            seed_position(position_source, forward)
            # A contact can begin between the idle check and the grab. Seed
            # its keys too; never synthesize an in-progress mechanical press.
            for source in sources:
                for code in source.active_keys():
                    if code != ecodes.BTN_LEFT:
                        forwards[source.fd].write(ecodes.EV_KEY, code, 1)
                forwards[source.fd].syn()

        try:
            while running:
                ready = selector.select(0.25)
                if (any(selected.fd == session.fd for selected, _mask in ready)
                        and session.lost_foreground()):
                    break
                pending = []
                for selected, _mask in ready:
                    if selected.fileobj in sources:
                        pending.extend((event, selected.fileobj.fd) for event in selected.fileobj.read())
                # Read all ready nodes before dispatching, so duplicate switch
                # reports on sibling nodes keep their physical timestamp order.
                for event, source_fd in sorted(pending, key=lambda item: (item[0].sec, item[0].usec)):
                    if grabbed:
                        router.event(event, forwards[source_fd], source_id=source_fd)
                for selected, _mask in ready:
                    if selected.fileobj is listener:
                        client, _ = listener.accept()
                        if peer_uid(client) != uid:
                            client.close()
                            continue
                        client.setblocking(False)
                        clients.add(client)
                        selector.register(client, selectors.EVENT_READ)
                    elif selected.fd == session.fd or selected.fileobj in sources:
                        continue
                    else:
                        client = selected.fileobj
                        try:
                            data = client.recv(MAX_MESSAGE + 1)
                            if not data:
                                disconnect(client)
                                continue
                            if len(data) > MAX_MESSAGE:
                                raise ValueError("Control message too large")
                            request = json.loads(data)
                            command = request["command"]
                            if command == "status":
                                response = {"pid": os.getpid(), "forwarded": forward.name,
                                            "keyboard": keyboard.name,
                                            "session": session.id.decode(),
                                            "devices": [output.name for output in forwards.values()],
                                            "enabled": owner is not None, "grabbed": bool(grabbed)}
                            elif command == "enable":
                                if owner is not None and owner is not client:
                                    raise ValueError("This touchpad is already controlled by another launcher")
                                settings = validate_settings(request["settings"])
                                router.configure(settings)
                                owner = client
                                response = {"enabled": True}
                            elif command == "disable":
                                if owner is not None and owner is not client:
                                    raise ValueError("Another launcher owns the active bridge")
                                router.configure(None)
                                owner = None
                                response = {"enabled": False}
                            elif command == "shutdown":
                                if owner is not None:
                                    raise ValueError("Stop the toggle launcher before shutting down its bridge")
                                running = False
                                response = {"stopped": True}
                            else:
                                raise ValueError("Unknown bridge command")
                            client.send(json.dumps(response).encode())
                        except (ValueError, KeyError, TypeError) as error:
                            try:
                                client.send(json.dumps({"error": str(error)}).encode())
                            except OSError:
                                disconnect(client)
                        except (ConnectionError, BlockingIOError):
                            disconnect(client)
                grab_if_idle()
        finally:
            try:
                router.release()
            finally:
                for source in grabbed:
                    with contextlib.suppress(OSError):
                        source.ungrab()
                for client in clients:
                    client.close()


class Connection:
    def __init__(self, key):
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.socket.settimeout(5)
        try:
            self.socket.connect(address(os.getuid(), key))
            if peer_uid(self.socket) != os.getuid():
                raise RuntimeError("Unexpected bridge owner")
        except BaseException:
            self.socket.close()
            raise

    def request(self, command, **values):
        self.socket.sendall(json.dumps({"command": command, **values}).encode())
        data = self.socket.recv(MAX_MESSAGE)
        if not data:
            raise RuntimeError("Forwarding bridge exited")
        response = json.loads(data)
        if "error" in response:
            raise RuntimeError(response["error"])
        return response

    def close(self):
        self.socket.close()


def connect_or_start(key, cancelled=lambda: False):
    try:
        connection = Connection(key)
    except (ConnectionRefusedError, FileNotFoundError):
        pass
    else:
        try:
            if connection.request("status").get("session"):
                return connection
            # An idle bridge from an older checkout can still hold the grab.
            # Its shutdown command refuses while another launcher owns it.
            connection.request("shutdown")
            if connection.socket.recv(1):
                raise RuntimeError("The previous forwarding bridge did not exit")
        except BaseException:
            connection.close()
            raise
        connection.close()
    command = ["/usr/bin/python3", str(Path(__file__).resolve()), "--serve", str(os.getuid()), key]
    # Most desktops restrict raw evdev access. Authorization is needed only
    # for the first bridge, never for later mode changes.
    command.insert(0, "pkexec")
    process = subprocess.Popen(command, start_new_session=True)
    try:
        while True:
            if cancelled():
                raise RuntimeError("Bridge startup cancelled")
            try:
                connection = Connection(key)
                # A root process binds before dropping privilege. Do not trust
                # or use the socket until it belongs to our own UID.
                return connection
            except (ConnectionRefusedError, FileNotFoundError, RuntimeError):
                if process.poll() is not None:
                    if process.returncode:
                        raise RuntimeError(f"Could not start forwarding bridge (exit {process.returncode})")
                    raise RuntimeError("Forwarding bridge exited during startup")
                time.sleep(0.05)
    except BaseException:
        # A pending pkexec prompt may be owned by root. If it cannot be
        # terminated, a later authorization can only create an idle bridge;
        # no click mapping is enabled without a live controller connection.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            process.terminate()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", nargs=2, metavar=("UID", "DEVICE_KEY"))
    parser.add_argument("--shutdown", action="store_true")
    args = parser.parse_args()
    if args.serve:
        serve(int(args.serve[0]), args.serve[1])
    elif args.shutdown:
        from configure_input_remapper import find_group
        connection = Connection(find_group().key)
        try:
            connection.request("shutdown")
        finally:
            connection.close()
    else:
        parser.error("Choose --serve or --shutdown")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(f"Forwarding bridge: {error}")
