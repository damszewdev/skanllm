#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
image=skanllm-appimage-builder

podman build --platform linux/amd64 \
	-f "$root/packaging/Containerfile" -t "$image" "$root"
podman run --rm \
	--platform linux/amd64 \
	--security-opt label=disable \
	-e APPIMAGE_EXTRACT_AND_RUN=1 \
	-v "$root:/workspace" \
	-w /workspace \
	"$image" \
	sh scripts/build_appimage_in_container.sh
