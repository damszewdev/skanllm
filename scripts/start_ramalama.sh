#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"

if [ -x .venv/bin/skanllm ]; then
	exec .venv/bin/skanllm serve --detach "$@"
fi

exec python3 -m skanllm_app serve --detach "$@"
