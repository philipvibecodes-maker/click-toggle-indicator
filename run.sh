#!/usr/bin/env bash
set -euo pipefail

project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

if [[ ${XDG_SESSION_TYPE:-x11} != x11 ]]; then
    echo "click-toggle-indicator requires an X11 session (current: ${XDG_SESSION_TYPE:-unknown})." >&2
    exit 1
fi

for command in python3 flock xinput; do
    if ! command -v "$command" >/dev/null 2>&1; then
        echo "Missing required command: $command" >&2
        echo "Run ./setup.sh after installing input-remapper." >&2
        exit 1
    fi
done

# Every launcher shares this lock, including instances started by the tray app.
lock_dir=${XDG_RUNTIME_DIR:-/tmp/click-toggle-indicator-$UID}
mkdir -p "$lock_dir"
exec 9>"$lock_dir/click-toggle-indicator.lock"
if ! flock -n 9; then
    echo "Click toggles are already running. Stop the other launcher first." >&2
    exit 1
fi

# The persistent bridge owns the device lifetime. This process only leases its
# click mapping and runs the indicator; stopping it restores native clicks.
exec /usr/bin/python3 "$project_dir/tools/toggle_session.py" "$@"
