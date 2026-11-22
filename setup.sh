#!/usr/bin/env bash
set -euo pipefail

project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

if ! command -v input-remapper-control >/dev/null 2>&1; then
    echo "Input Remapper is not installed." >&2
    echo "Install it with: sudo apt install input-remapper" >&2
    exit 1
fi

python3 "$project_dir/tools/configure_input_remapper.py" --install "$@"

python3 "$project_dir/tools/install_desktop_entries.py"

echo
echo "Search your applications for Trackpad Toggle Settings to open the configurator."
echo "Search for enable trackpad toggle or disable trackpad toggle to start or stop it."
echo "Device saved and legacy preset installed. The launcher uses a persistent forwarding bridge."
echo "Its first Start requests device access; later mode changes reuse the same trackpad."
echo "Build and run with:"
echo "  make"
echo "  ./run.sh"
