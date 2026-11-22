#!/usr/bin/python3
"""Lease toggle mode from the persistent bridge while an indicator is alive."""

import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import time

from configure_input_remapper import find_group
from forwarding_bridge import connect_or_start
from settings import appearance_args, load_settings

PROJECT = Path(__file__).resolve().parents[1]


def main():
    stopped = False

    def stop(_signum, _frame):
        nonlocal stopped
        stopped = True

    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, stop)
    settings = load_settings()
    subprocess.run(["xinput", "list", "--name-only"], check=True, capture_output=True)
    connection = connect_or_start(find_group().key, cancelled=lambda: stopped)
    child = None
    ready_read, ready_write = os.pipe()
    lifetime_read, lifetime_write = os.pipe()
    try:
        status = connection.request("status")
        if status["enabled"]:
            raise RuntimeError("The selected touchpad already has an active toggle launcher")
        # Wait for desktop hotplug before taking the physical grab. This is a
        # one-time enumeration step; retained devices are already present later.
        deadline = time.monotonic() + 10
        while not stopped:
            result = subprocess.run(["xinput", "list", "--name-only"],
                                    check=True, capture_output=True, text=True)
            if {*status["devices"], status["keyboard"]} <= set(result.stdout.splitlines()):
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("X11 did not recognize the forwarded touchpad")
            time.sleep(0.05)
        if stopped:
            return 0
        env = {**os.environ, "CLICK_TOGGLE_READY_FD": str(ready_write),
               "CLICK_TOGGLE_LIFETIME_FD": str(lifetime_read)}
        if os.environ.get("CLICK_TOGGLE_GNOME") == "1":
            command = ["/usr/bin/python3", str(PROJECT / "tools/gnome_indicator_bridge.py")]
        else:
            command = [str(PROJECT / "click-toggle-indicator"),
                       "--toggle-keycode", "202", "--hold-button", "1",
                       "--right-toggle-keycode", "197", "--right-hold-button", "3",
                       *appearance_args(settings), *sys.argv[1:]]
        child = subprocess.Popen(command, env=env, pass_fds=(ready_write, lifetime_read))
        os.close(ready_write)
        ready_write = None
        os.close(lifetime_read)
        lifetime_read = None
        with selectors.DefaultSelector() as selector:
            selector.register(ready_read, selectors.EVENT_READ)
            deadline = time.monotonic() + 10
            while not stopped:
                if selector.select(0.05):
                    if os.read(ready_read, 1) != b"1":
                        raise RuntimeError("Indicator exited before it was ready")
                    break
                if child.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Indicator did not become ready")
        if stopped:
            return 0
        connection.request("enable", settings=settings)
        print("Click toggles running. Ctrl-C restores ordinary clicks; forwarding stays ready.", flush=True)
        while not stopped and child.poll() is None:
            # Detect a failed/unplugged bridge and release held XTEST buttons.
            connection.request("status")
            time.sleep(0.05)
        return 0 if stopped else child.returncode
    finally:
        # Clear routing before releasing XTEST holds. EOF is a second fail-safe
        # for abrupt launcher loss and never tears down the virtual trackpad.
        connection.close()
        if lifetime_write is not None:
            os.close(lifetime_write)
        if child is not None:
            if child.poll() is None:
                child.terminate()
            child.wait()
        for fd in (ready_read, ready_write, lifetime_read):
            if fd is not None:
                os.close(fd)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Click toggles: {error}")
