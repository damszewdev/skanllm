#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
arch=$(uname -m)
version=$(sed -n 's/^version = "\(.*\)"/\1/p' "$root/pyproject.toml" | head -1)
quick=/tmp/skanllm-quick-sharun
repo=https://raw.githubusercontent.com/pkgforge-dev/Anylinux-AppImages
rev=b00d53f92c825818f3d86c77bad577d79acc17d2

curl -fsSL \
	"$repo/$rev/useful-tools/quick-sharun.sh" -o "$quick"
expected=7b5cc70a34dce1bf5f3be20918f6d97f9732fc7d38201f4e8044452b5180b742
actual=$(sha256sum "$quick" | awk '{print $1}')
if [ "$actual" != "$expected" ]; then
	echo "quick-sharun.sh checksum mismatch: $actual" >&2
	exit 1
fi
chmod +x "$quick"

cat > /usr/bin/skanllm-qt <<'EOF'
#!/bin/sh
exec python3 -m skanllm_qt "$@"
EOF
chmod +x /usr/bin/skanllm-qt

cat > /usr/bin/skanllm <<'EOF'
#!/bin/sh
exec python3 -m skanllm_cli "$@"
EOF
chmod +x /usr/bin/skanllm

cat > /usr/bin/skanllm-appimage <<'EOF'
#!/bin/sh
if [ "$#" -eq 0 ]; then
	exec python3 -m skanllm_qt
fi
exec python3 -m skanllm_cli "$@"
EOF
chmod +x /usr/bin/skanllm-appimage
install -Dm644 desktop/skanllm.desktop \
	/usr/share/applications/skanllm.desktop
for size in 32 128 256 512; do
	install -Dm644 "desktop/icons/icon-$size.png" \
		"/usr/share/icons/hicolor/${size}x${size}/apps/skanllm.png"
done
install -Dm644 desktop/icons/skanllm.svg \
	/usr/share/icons/hicolor/scalable/apps/skanllm.svg

rm -rf "$root/AppDir"
export APPDIR="$root/AppDir"
export DESKTOP=/usr/share/applications/skanllm.desktop
export ICON=/usr/share/icons/hicolor/256x256/apps/skanllm.png
export OUTPATH="$root/dist"
export OUTNAME="skanllm-$version-$arch-build.AppImage"
export MAIN_BIN=skanllm-appimage
export STARTUPWMCLASS=skanllm
export DEPLOY_PYTHON=1
export DEPLOY_QT=1
export QT_DIR=qt6
export DEPLOY_QT_WEB_ENGINE=0
export DEPLOY_QML=0
export DEPLOY_GTK=1
export GTK_DIR=gtk-3.0
export USE_HOST_DRIVERS=1
export ADD_HOOKS=fix-namespaces.hook
export STRACE_BINARY=skanllm-qt
export STRACE_TIME=5
export APPIMAGE_EXTRACT_AND_RUN=1
export VERSION="$version"

mkdir -p "$OUTPATH"
site_packages=$(python3 -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
export QT_LOCATION="$site_packages/skanllm-python/PySide6/Qt"
# Essentials ships optional plugins that require add-ons unused by the QtWidgets UI.
rm -rf "$QT_LOCATION/qml" \
	"$QT_LOCATION/plugins/designer" \
	"$QT_LOCATION/plugins/qmltooling" \
	"$QT_LOCATION/plugins/sqldrivers" \
	"$QT_LOCATION/plugins/wayland-graphics-integration-server"
rm -f "$QT_LOCATION/plugins/imageformats/libqpdf.so" \
	"$QT_LOCATION/plugins/platforminputcontexts/libqtvirtualkeyboardplugin.so"
set -- /usr/bin/skanllm /usr/bin/skanllm-qt /usr/bin/skanllm-appimage /usr/bin/zenity /usr/bin/pandoc /usr/bin/caesiumclt \
	/usr/bin/ddjvu /usr/bin/djvused \
	"$site_packages/skanllm-python/PySide6/QtCore.abi3.so" \
	"$site_packages/skanllm-python/PySide6/QtGui.abi3.so" \
	"$site_packages/skanllm-python/PySide6/QtWidgets.abi3.so"
for lib in $(find "$site_packages/skanllm-python" -type f -name '*.so*' \
	! -path '*/PySide6/*' -print); do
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
    if patched == data and b"/tmp/" in data and b"haskell-pandoc" in data:
        raise SystemExit(f"pandoc data path was not patched in {path}")
    if patched != data:
        path.write_bytes(patched)
PY
"$quick" --make-appimage
"$quick" --test "$OUTPATH/$OUTNAME"
mv -f "$OUTPATH/$OUTNAME" "$OUTPATH/skanllm-$version-$arch.AppImage"
