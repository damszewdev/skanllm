#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"

site_packages=$(python3 -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
rm -rf "$site_packages/skanllm-app"
python3 -m pip install --break-system-packages --ignore-installed \
	--target "$site_packages/skanllm-app" .
printf '%s\n' skanllm-app > "$site_packages/skanllm-app.pth"

scripts/build_sidecar.sh

cd desktop
npm ci
npx tauri build --no-bundle

cd "$root"
scripts/package_appimage.sh
