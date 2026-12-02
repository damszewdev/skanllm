#!/bin/sh
# Buduje packaging/macos/skanllm.icns z PNG-ek desktop/icons.
#
# Użycie:
#   sh packaging/macos/make_icns.sh
#   sh packaging/macos/make_icns.sh desktop/icons packaging/macos/skanllm.icns
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
src=${1:-$root/desktop/icons}
out=${2:-$root/packaging/macos/skanllm.icns}

for size in 32 128 256 512; do
	if [ ! -f "$src/icon-$size.png" ]; then
		echo "Brak $src/icon-$size.png" >&2
		exit 1
	fi
done

work=$(mktemp -d)
trap 'rm -rf "$work"' 0 HUP INT TERM
iconset=$work/skanllm.iconset
mkdir -p "$iconset"

scale() {
	sips -z "$2" "$2" "$1" --out "$3" >/dev/null
}

scale "$src/icon-32.png" 16 "$iconset/icon_16x16.png"
scale "$src/icon-32.png" 32 "$iconset/icon_16x16@2x.png"
scale "$src/icon-32.png" 32 "$iconset/icon_32x32.png"
scale "$src/icon-128.png" 64 "$iconset/icon_32x32@2x.png"
scale "$src/icon-128.png" 128 "$iconset/icon_128x128.png"
scale "$src/icon-256.png" 256 "$iconset/icon_128x128@2x.png"
scale "$src/icon-256.png" 256 "$iconset/icon_256x256.png"
scale "$src/icon-512.png" 512 "$iconset/icon_256x256@2x.png"
scale "$src/icon-512.png" 512 "$iconset/icon_512x512.png"
scale "$src/icon-512.png" 1024 "$iconset/icon_512x512@2x.png"

iconutil -c icns "$iconset" -o "$out"
echo "$out ($(wc -c <"$out") B)"
