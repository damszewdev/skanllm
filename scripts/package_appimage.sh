#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
arch=$(uname -m)
quick=/tmp/skanllm-quick-sharun
repo=https://raw.githubusercontent.com/pkgforge-dev/Anylinux-AppImages
rev=b00d53f92c825818f3d86c77bad577d79acc17d2

curl -fsSL \
	"$repo/$rev/useful-tools/quick-sharun.sh" -o "$quick"
chmod +x "$quick"

install -Dm755 desktop/src-tauri/target/release/skanllm-desktop \
	/usr/bin/skanllm-desktop
install -Dm755 desktop/src-tauri/binaries/skanllm-web-"$arch"-unknown-linux-gnu \
	/usr/bin/skanllm-web
install -Dm644 desktop/skanllm.desktop \
	/usr/share/applications/skanllm.desktop
install -Dm644 desktop/icons/icon-256.png \
	/usr/share/icons/hicolor/256x256/apps/skanllm.png

rm -rf "$root/AppDir"
export APPDIR="$root/AppDir"
export DESKTOP=/usr/share/applications/skanllm.desktop
export ICON=/usr/share/icons/hicolor/256x256/apps/skanllm.png
export OUTPATH="$root/dist"
export OUTNAME="skanllm-$arch-build.AppImage"
export MAIN_BIN=skanllm-desktop
export STARTUPWMCLASS=skanllm-desktop
export DEPLOY_PYTHON=1
export DEPLOY_GTK=1
export GTK_DIR=gtk-3.0
export WEBKIT2GTK_DIR=/usr/lib/webkit2gtk-4.1
export USE_HOST_DRIVERS=1
export ADD_HOOKS=fix-namespaces.hook
export STRACE_BINARY=skanllm-desktop
export STRACE_TIME=5
export APPIMAGE_EXTRACT_AND_RUN=1

mkdir -p "$OUTPATH"
site_packages=$(python3 -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
set -- /usr/bin/skanllm-desktop /usr/bin/skanllm-web /usr/bin/zenity /usr/bin/pandoc /usr/bin/caesiumclt
for lib in $(find "$site_packages/skanllm-app" -type f -name '*.so*' -print); do
	set -- "$@" "$lib"
done

"$quick" "$@"
# Sharun rewrites Pandoc's data path to a temporary directory; keep it relative to AppDir.
python3 - <<'PY'
import os
import re
from pathlib import Path

for path in (Path(os.environ["APPDIR"]) / "lib").glob("libHSpandoc-*.so"):
    data = path.read_bytes()
    patched = re.sub(rb"/tmp/[A-Za-z0-9_=-]{5}/haskell-pandoc", b"./share/haskell-pandoc/./", data)
    if patched != data:
        path.write_bytes(patched)
PY
"$quick" --make-appimage
"$quick" --test "$OUTPATH/$OUTNAME"
mv -f "$OUTPATH/$OUTNAME" "$OUTPATH/skanllm-$arch.AppImage"
