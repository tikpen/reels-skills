#!/bin/bash
set -eu
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
base="$(cd "$(dirname "$0")" && pwd)"
for python in "${IG_PYTHON:-}" "$HOME/.venvs/ig-reels/bin/python3" "$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3" "$(command -v python3 || true)" /usr/bin/python3; do
    if [[ -f "$python" && -x "$python" ]]; then
        exec "$python" -I -B -X utf8 "$base/launch.py" "$@"
    fi
done
echo "未找到 Python 3，请按照使用说明安装。" >&2
exit 2
