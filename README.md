# click-toggle-indicator

An Ubuntu X11 utility that turns the touchpad's mechanical left and right clicks into
click-to-hold controls:

1. when no button is held, a physical click on the left or right half holds the
   corresponding mouse button;
2. while either button is held, the next physical click anywhere on the clickpad
   releases it without pressing another button;
3. a translucent blue dot appears left or right of the cursor for the corresponding
   held button.

Ordinary tap-to-click continues to behave normally.

## How click and tap are separated

The kernel reports the mechanical switch as `BTN_LEFT` (event code **272**) and touch
contact as `BTN_TOUCH` (code **330**). A persistent forwarding bridge changes code 272 to the
otherwise-unused keyboard key `KEY_F24` (code 194). Xorg receives that evdev key as
raw X11 keycode 202 (`194 + 8`), which the daemon grabs without requiring a keysym in
the active keyboard layout. A physical press in the configured right-side region
is mapped to `KEY_F19` (189 / raw X11 keycode 197). One daemon
handles both keys so a finger crossing the midpoint while the switch is pressed
cannot toggle both buttons. Code 330 is never remapped. While disabled, the bridge
forwards the original mechanical button events too, so libinput handles ordinary
clicks. Start, Stop, and Apply retain the same virtual trackpad and its settings.

## Requirements

- an active local Ubuntu **X11** session managed by systemd-logind;
- Input Remapper (device discovery and legacy presets), `python3-evdev`, `pkexec`,
  `xinput`, `gcc`, `make`, `pkg-config`, and Python 3;
- development packages for Xlib, XInput, XTest, XFixes, Xext, and Xrender.

```sh
sudo apt install input-remapper python3-evdev pkexec xinput build-essential pkg-config \
  libx11-dev libxi-dev libxtst-dev libxfixes-dev libxext-dev libxrender-dev
```

The normal launcher uses its own forwarding bridge. The Input Remapper service
is needed only for legacy presets and the legacy end-to-end test suite.

## Set up, build, and run

```sh
./setup.sh
make
./run.sh
```

`setup.sh` first checks Input Remapper device groups. If ordinary user permissions
hide them, it uses `pkexec` to run Input Remapper's own read-only device listing with
the same visibility as its daemon. It saves the selection and installs a narrowly
scoped preset in your user configuration. It refuses to overwrite a different preset
with the same name unless passed `--force`.

Setup also installs three application launchers in
`${XDG_DATA_HOME:-~/.local/share}/applications`:

- **Trackpad Toggle Settings** opens the configurator; search for **trackpad settings**.
- **Enable Click-to-Hold** enables click toggles without opening the window;
  search for **enable trackpad toggle**.
- **Disable Click-to-Hold** stops toggles controlled by the configurator and
  releases any held buttons; search for **disable trackpad toggle**.

Selecting a search result runs its command; typing the search terms alone does
not change anything. These require the optional GTK/tray dependencies below.
The launchers point to this checkout; rerun `./setup.sh` if you move it. Run
setup as your ordinary desktop user. To refresh just these launchers without
changing the Input Remapper preset, run `python3 tools/install_desktop_entries.py`.

The launchers have distinct touchpad icons: blue sliders for settings, a green
play badge for Enable, and a red stop badge for Disable. Settings has
**trackpad** and **toggle** in its name; the commands keep those terms as
keywords so generic searches favor settings while explicit enable/disable
queries still find the commands. GNOME controls the final order; desktop files
have no fixed search-priority setting. Setup installs the SVG icons in
`${XDG_DATA_HOME:-~/.local/share}/icons/hicolor/scalable/apps`.
Each launcher references its installed SVG by absolute path so an existing
icon-theme cache cannot hide a newly installed icon.

If more than one matching device exists, use one of the exact root-visible keys shown
by setup (normally also shown in the Input Remapper GUI):

```sh
INPUT_REMAPPER_DEVICE='Your Touchpad Name' ./setup.sh
INPUT_REMAPPER_DEVICE='Your Touchpad Name' ./run.sh
```

The first Start asks through `pkexec` for permission to open the selected device
and create its virtual trackpad and trigger keyboard. The bridge then drops root
privileges and runs as your desktop user. Later starts reuse it without another
device handoff or authorization. Stop any older `run.sh` instance before using the
new launcher; another remapper must not grab the same physical trackpad.

Stop with Ctrl-C. The launcher releases held buttons and restores ordinary clicks.
The forwarding process stays ready while your desktop is in the foreground, even
after the configurator quits. Switching users or logging out releases the
physical trackpad and removes the forwarded devices. Start again when you
return to your desktop. To release the physical trackpad before leaving your
session, stop toggles and run:

```sh
/usr/bin/python3 tools/forwarding_bridge.py --shutdown
```

The next Start then needs a fresh bridge. The first setup/device handoff can still
take time; subsequent mode and settings changes do not recreate the trackpad.
If a bridge from an older checkout still has the trackpad, use the shutdown
command from the account that started it after stopping that account's toggles.

The indicator is translucent blue by default. Customize it by passing daemon options
through the launcher:

```sh
./run.sh --color '#22c55e' --opacity 0.8 --size 22 --offset-x 24 --offset-y 12
```

## GTK configurator and tray icon

Install the optional GTK/tray dependencies, then launch the configurator:

```sh
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1
make
./configure.sh
```

On GNOME, enable the Ubuntu AppIndicators extension (package
`gnome-shell-extension-appindicator`) so the tray icon is visible. The tray menu
opens **Configure…**, starts/stops toggles, and quits. Closing the settings window
leaves the tray running; Ctrl+Q closes the configuration window the same way.
The tray menu’s Quit releases held buttons and restores ordinary clicks.
`./configure.sh --tray` starts with the window hidden. Starting the configurator
does not start the forwarding bridge until you choose Start.

To enable click toggles immediately using your saved settings, use
`./configure.sh --start`, or `./configure.sh --tray --start` to start in the tray.
If the configurator is already open, `--start` enables its toggles without
creating another instance; toggles that are already running are left running.
You can also append `--start` to the desktop launcher's `Exec=` line.
Use `./configure.sh --tray --stop` to stop toggles through an existing
configurator. Enable/disable requests received during an operation are queued;
the latest request takes effect when that operation finishes. These commands
control the configurator's child; a separately started `./run.sh` is still
stopped with Ctrl-C in its terminal.
Startup errors appear in the settings window, including when using `--tray`.

Hold **Alt** to reveal the configuration window's mnemonic letters. Use
**Alt+C/I** for Click regions/Indicators, **Alt+B** for the backend, **Alt+A**
to Apply, **Alt+D** to Discard edits, **Alt+U** to Reset defaults, **Alt+S** to
Start, and **Alt+P** to Stop. On Click regions, **Alt+L/N/T** select the left
boundary, toggle the corner restriction, and select its top boundary. On
Indicators, **Alt+L/R** select the left/right color controls, **Alt+H/V** select
the left horizontal/vertical offsets (Tab reaches the corresponding right
offset), and **Alt+M/O** select diameter/opacity. **Ctrl+Q** closes to the tray.

The **Click regions** tab previews the touchpad. Set where right click begins as a
percentage from the left. Enable **Restrict right click to the bottom-right corner**
and choose where that rectangle begins from the top. Everything outside the blue
rectangle produces left click. For compatibility with legacy Input Remapper
presets, the controls use half-percent increments and skip from
49.5% to 50.5% (the original default). ABS_X/ABS_Y must increase left-to-right and
top-to-bottom, as on ordinary clickpads.

The **Indicators** tab sets independent left/right colors and horizontal/vertical
cursor offsets, plus shared diameter and opacity. Offsets measure from the pointer
hotspot to the dot’s top-left; negative values move left/up. The preview shows both
dots together at actual size, with the desktop’s themed cursor anchored in the
center. Drag either dot with the primary mouse button to change its position;
the numeric offsets update as you drag. Click Apply to save. Changing one dot’s
offset moves only that dot; distant dots are clipped
at the preview’s edges. X11 dimensions use device pixels and GNOME dimensions
use logical pixels, matching their respective displays. Only the held button’s
dot appears during use.

**Discard edits** restores the last saved settings and the last applied backend
choice for this session. **Apply** is greyed out while the form matches those
values, and becomes available when you edit a control or drag a dot. Edits remain
in the form when the window is closed; Discard explicitly removes them.

**Apply** saves settings and the legacy preset for the selected touchpad. If this
tray app is running toggles, it releases any hold, restarts the indicator, and
updates routing on the existing forwarding bridge. **Start** also applies the form.
Run `./setup.sh` first to select a
device, especially if detection is ambiguous. Errors appear below the controls;
manually edited or unrelated presets remain protected from replacement.
Stop any separately launched `run.sh`/`run-gnome.sh` before starting from the tray.
A launcher lock prevents multiple input daemons from running simultaneously.

Settings live in `~/.config/click-toggle-indicator/settings.json` (or under
`XDG_CONFIG_HOME`). Both command-line launchers read saved appearance settings;
`run.sh` arguments override those values for that invocation. `--color` and
`--offset-y` affect both indicators; put `--right-color`/`--right-offset-y` after
them to override the right indicator separately. The bridge reads region settings
on each Start; Apply also updates the legacy preset. Choose **X11 overlay**
or **GNOME Shell extension** for the current tray session; the GNOME backend requires
the extension below. After updating this checkout, reinstall the extension and log
out/in once to load its new configuration interface.

## Test

See [docs/TESTING.md](docs/TESTING.md) for real virtual-trackpad tests, isolated
GNOME/tray screenshot checks, captured evidence, and known input-stack limitations.


```sh
make check
```

For the optional GTK smoke test (also needs `dbus-run-session`, `xvfb-run`,
`python3-pil`, and the Adwaita cursor theme):

```sh
make check-gui
# Optionally keep preview screenshots:
./tests/gtk-smoke.sh /tmp/click-toggle-screenshots
```

This runs on a private X server and D-Bus session. It checks window/tray actions,
saving, daemon restart, release on Stop, and rollback; physical-device injection is
mocked.

Settings tests also exercise generated regions through Input Remapper’s real event
pipeline using mocked input/output devices. They do not inject desktop events.

The integration test uses Xvfb when installed and otherwise reports a skip. Hardware
event separation can be inspected with `sudo evtest`: a physical click should show
code 272, while finger contact shows code 330.

For an end-to-end test on a live X11 desktop, stop any running toggle instances and run:

```sh
sudo apt install gnome-terminal xdotool x11-utils
make check-e2e
```

This test requires Input Remapper, Python `evdev`, GNOME Terminal, `xdotool`, `xwininfo`, `xprop`,
and write access to `/dev/uinput`.
It creates a temporary virtual touchpad and preset, sends physical-style clicks
through Input Remapper, and checks both synthetic mouse buttons. It also checks
left-click toggling while another X11 client grabs the keyboard and drags a
private GNOME Terminal window by its titlebar. The test removes its device and preset
when finished; it does not change the saved touchpad selection.

See [DESIGN.md](DESIGN.md) for the explored implementation alternatives.

## GNOME Shell indicator prototype

The `prototype/gnome-shell-indicator` branch includes an alternative display for
**GNOME Shell 46 on X11**. A Shell actor follows the pointer on the compositor's
frame clock, drawing an antialiased blue dot with a light/dark outline. Application
cursors (text, resize, links, drag, animated cursors) remain under application control.
The original daemon still handles mechanical clicks, taps, and synthetic buttons;
this prototype does **not** add Wayland input support.

Install the extension and the Python GObject bindings:

```sh
sudo apt install python3-gi
make
./tools/install_gnome_extension.sh
```

Log out and back in so GNOME discovers the extension, then enable it:

```sh
gnome-extensions enable click-toggle-indicator@personal-utilities
```

After the usual `./setup.sh`, stop any running `./run.sh` instance and launch:

```sh
./run-gnome.sh
```

Ctrl-C stops the daemon, releases the held button, hides the dot, and stops the
Input Remapper injection. Disabling the extension (including on session lock)
makes the bridge stop the daemon; restart `./run-gnome.sh` after unlocking.
The original `./run.sh` still uses the X11 indicator for comparison.

The prototype reads the saved appearance settings at startup. Use the GTK
configurator to change colors, offsets, size, and opacity. Launcher appearance flags
are not supported by `run-gnome.sh`; use `run.sh` for command-line overrides. The
Shell dot keeps its offset at screen edges, so it may be partially offscreen; the
X11 overlay moves back onto the screen at the edges.

Movement is updated once per compositor frame while held; a hardware cursor can
still move ahead of a separately rendered actor. This removes the external X11
window-following loop but does not guarantee zero visible lag. Active holds also
keep the frame clock running, even when the pointer is stationary.

`make check` covers the original input behavior, the external display state stream,
and release on bridge loss. The extension has also been checked in an isolated
GNOME 46 compositor for loading, pointer offsets, rendering, expiry, and cleanup.
The real daemon-to-Shell bridge and button release on extension disable were also
verified using a private X server.
Physical touchpad behavior, perceived lag, fractional scaling, multiple monitors,
fullscreen applications, and locking still need validation on the target desktop.

To return to the original display, stop `run-gnome.sh` and use `./run.sh`. To disable
the prototype extension:

```sh
gnome-extensions disable click-toggle-indicator@personal-utilities
```
