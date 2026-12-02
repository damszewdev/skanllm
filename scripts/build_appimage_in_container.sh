#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"

site_packages=$(python3 -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
rm -rf "$site_packages/skanllm-app"
python3 -m pip install --break-system-packages --ignore-installed \
	--retries 5 --timeout 60 \
	--target "$site_packages/skanllm-app" '.[desktop]'
printf '%s\n' skanllm-app > "$site_packages/skanllm-app.pth"

scripts/package_appimage.sh
