#!/bin/sh
set -eu
task_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$task_dir"
if ! /bin/sh ./volumen_100.sh; then
    echo "El sistema todavía no ofrece una salida de audio para fijar al 100 %." >&2
fi
exec /usr/bin/python3 "$task_dir/pinball.py" "$@"
