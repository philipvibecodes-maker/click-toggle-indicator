#!/usr/bin/env bash
set -euo pipefail

project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

if ! command -v input-remapper-control >/dev/null 2>&1; then
    echo "Input Remapper is not installed." >&2
    echo "Install it with: sudo apt install input-remapper" >&2
    exit 1
fi

python3 "$project_dir/tools/configure_input_remapper.py" --install "$@"

python3 - "$project_dir" <<'PY'
import os
from pathlib import Path
import sys

project_dir = Path(sys.argv[1])
data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
if not data_home.is_absolute():
    data_home = Path.home() / ".local/share"
applications_dir = data_home / "applications"
applications_dir.mkdir(parents=True, exist_ok=True)

# Exec quoting is decoded after desktop-entry string escaping. Literal percent
# signs must also be escaped so they are not interpreted as field codes.
command = str(project_dir / "configure.sh").replace("%", "%%")
for character in ('\\', '"', '`', '$'):
    command = command.replace(character, '\\' + character)
command = ('"' + command + '"').replace('\\', '\\\\')
command = command.replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')
desktop_file = applications_dir / "click-toggle-settings.desktop"
desktop_file.write_text(
    "[Desktop Entry]\n"
    "Type=Application\n"
    "Name=Click Toggle Settings\n"
    "Comment=Configure touchpad click toggles and cursor indicators\n"
    f"Exec=/bin/bash {command}\n"
    "Icon=input-touchpad\n"
    "Terminal=false\n"
    "Categories=Settings;HardwareSettings;\n"
    "Keywords=touchpad;mouse;click;toggle;configuration;\n",
    encoding="utf-8",
)
print(f"Application launcher installed: {desktop_file}")
PY

echo
echo "Search your applications for Click Toggle Settings to open the configurator."
echo "Preset installed. Build and run with:"
echo "  make"
echo "  ./run.sh"
