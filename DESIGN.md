# Design alternatives

Linux reports the mechanical switch as `EV_KEY/BTN_LEFT` (code 272), while touch
contact used by tap-to-click is `BTN_TOUCH` (code 330). XInput sees both only after
libinput has converted them to logical button behavior, so XInput remapping alone
cannot reliably distinguish them.

## 1. Persistent evdev/uinput bridge + X11 grab + XTEST (implemented)

A forwarding process retains its evdev grabs and virtual touchpad across
enable, disable, and settings changes while the user's graphical login is in
the foreground. A privileged startup opens the
selected Input Remapper device group, creates its uinput devices, then drops to
the invoking user's UID/GID with supplementary groups cleared. Each switch or
position event node keeps its own clone, capabilities, properties, and identity;
the router shares contact coordinates across those nodes.

An authenticated abstract Unix SEQPACKET socket grants one launcher a mode lease.
Without that lease, original mechanical clicks are forwarded to libinput. While
enabled, the bridge changes `BTN_LEFT` 272 to F24, or F19 for the configured
right-side region. It remembers the destination for the whole mechanical press.
Changing mode releases that destination and consumes the rest of that press;
unchanged absolute coordinates remain available across settings changes.
`BTN_TOUCH` 330 is forwarded unchanged. Xorg exposes evdev `KEY_F24` 194 as raw X11
keycode 202; the daemon grabs that keycode directly, toggles logical button 1 through
XTEST, and displays an input-transparent cursor indicator. A keyboard
trigger is used because it remains grabbable while synthetic mouse button 1 is held;
a passive mouse-button grab cannot reliably receive the release toggle in that state.
One daemon receives both keycodes and treats a key transition during one switch press
as one click, including a brief release between the two key events.
When either synthetic button is held, the next physical click releases it regardless
of which half emits the trigger. Only a click starting with no held button can begin
a new hold.

- **Advantages:** separates the physical switch from touch contact and keeps
  pointer forwarding and native libinput settings stable across mode changes.
- **Costs:** requires X11, initial device authorization, and ownership of the
  forwarding lifecycle. Input Remapper remains a discovery/legacy dependency.
- **Fit:** selected implementation.

The launcher waits for X11 to enumerate the clone and for the indicator to signal
that its key grabs are ready before enabling click translation. Closing the mode
connection restores native clicks. A lifetime pipe from launcher to indicator
releases XTEST holds even after launcher SIGKILL; bridge loss also stops the
indicator. The bridge monitors the local graphical login through logind and
releases the physical trackpad as soon as that login loses the foreground, even
after the mode lease has ended. Explicit `forwarding_bridge.py --shutdown`
destroys idle devices. Unplugging the source or overflowing its evdev queue also
ends forwarding and releases the grabs. Start again after returning to the
desktop or reconnecting the device.

The legacy Input Remapper preset and D-Bus helpers remain available for comparison
and legacy tests; normal Start/Stop no longer calls them. The old startup approach
recreated the forwarded device on every change, interrupting pointer movement.

### GNOME Shell display prototype

The optional `--state-stdout` mode keeps the same X11 input handling but creates no
indicator windows. It emits newline-delimited `0` (off), `1` (left), or `2` (right)
on startup, state transitions, and shutdown. These are sides, independent of the
configured synthetic button numbers. If its output pipe loses its reader, the
daemon exits through its normal synthetic-button cleanup.

`tools/gnome_indicator_bridge.py` launches that mode, forwards each state over the
session bus to the extension's `SetState(u)` method on `org.gnome.Shell`, and renews
the display state every 500 ms. Pointer coordinates never pass through this bridge.
The extension hides stale state after two seconds. Failure to reach the extension
stops the daemon, releasing any held button; the existing launcher then stops
Input Remapper. Default extension lifecycle behavior disables the display on lock.

The extension uses a nonreactive `St.DrawingArea` in Shell's top chrome, with no
input region, and a `Clutter.Timeline` tied to the actor. While held, each frame
reads the current pointer position and applies a fixed offset directly. Cairo draws
the circle with antialiased alpha edges and contrasting outline rings. It neither
replaces nor hides the native cursor. A separate actor can still trail a hardware
cursor; the prototype is intended to evaluate how much this improves perceived lag.
The frame clock stops when the display is off. The current prototype targets Shell
46 and retains the X11 input backend; Wayland input would need a separate design.

## 2. Dedicated `libevdev` + `uinput` bridge

Exclusively clone the touchpad into a virtual device, translating only code 272.
The persistent implementation above adopts this lifecycle using Python evdev,
while retaining Input Remapper for device discovery and legacy presets.

- **Advantages:** self-contained and exact event handling.
- **Costs:** requires `/dev/uinput` permission, careful virtual-device recreation, and
  more responsibility for device discovery and lifecycle behavior.

## 3. Disable tapping + XInput remap

Disable libinput tapping temporarily, then remap X11 button 1 to a spare button.

- **Advantages:** very little native code and no low-level device access.
- **Costs:** tap-to-click stops working and user preferences must be restored safely.

## 4. Desktop automation

Use `xbindkeys` plus `xdotool mousedown`/`mouseup` and a separate overlay.

- **Advantages:** quick prototype.
- **Costs:** still needs click/tap separation, state files can race, and crashes can
  strand the synthetic button state.

## 5. Xorg/libinput modification

Implement toggle semantics inside the input stack.

- **Advantages:** clean source-level event semantics.
- **Costs:** system-wide installation, ABI sensitivity, and high maintenance burden.
