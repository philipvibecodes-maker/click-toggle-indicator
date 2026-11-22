#!/usr/bin/python3
"""Install searchable settings, enable, and disable launchers for this checkout."""

import os
from pathlib import Path
import shutil

PROJECT = Path(__file__).resolve().parents[1]


def desktop_string(value):
    return str(value).replace('\\', '\\\\').replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')


def install(project_dir=PROJECT):
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    if not data_home.is_absolute():
        data_home = Path.home() / ".local/share"
    applications_dir = data_home / "applications"
    applications_dir.mkdir(parents=True, exist_ok=True)
    icons_dir = data_home / "icons/hicolor/scalable/apps"
    icons_dir.mkdir(parents=True, exist_ok=True)

    # Exec quoting is decoded after desktop-entry string escaping. Literal
    # percent signs must not be interpreted as field codes.
    command = str(project_dir / "configure.sh").replace("%", "%%")
    for character in ('\\', '"', '`', '$'):
        command = command.replace(character, '\\' + character)
    command = ('"' + command + '"').replace('\\', '\\\\')
    command = command.replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')
    entries = (
        ("settings", "Trackpad Toggle Settings", "Click Toggle Settings", "Configure touchpad click toggles and cursor indicators", "",
         "configuration;configure;settings;"),
        ("enable", "Enable Click-to-Hold", "", "Enable touchpad click-to-hold toggles", " --tray --start",
         "enable;start;on;"),
        ("disable", "Disable Click-to-Hold", "", "Disable touchpad click-to-hold toggles", " --tray --stop",
         "disable;stop;off;"),
    )
    for suffix, name, generic_name, comment, arguments, keywords in entries:
        icon_name = f"click-toggle-{suffix}"
        icon_path = icons_dir / f"{icon_name}.svg"
        shutil.copyfile(project_dir / "assets/icons" / f"{icon_name}.svg", icon_path)
        desktop_file = applications_dir / f"click-toggle-{suffix}.desktop"
        desktop_file.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={name}\n"
            f"GenericName={generic_name}\n"
            f"Comment={comment}\n"
            f"Exec=/bin/bash {command}{arguments}\n"
            # File icons bypass stale or negatively cached theme-name lookups
            # in an already-running desktop session.
            f"Icon={desktop_string(icon_path)}\n"
            "Terminal=false\n"
            "Categories=Settings;HardwareSettings;\n"
            f"Keywords=touchpad;trackpad;mouse;click;toggle;{keywords}\n",
            encoding="utf-8",
        )
        print(f"Application launcher installed: {desktop_file}")


if __name__ == "__main__":
    install()
