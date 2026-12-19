#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"

site_packages=$(python3 -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
rm -rf "$site_packages/skanllm-python"
python3 -m pip install --break-system-packages --ignore-installed \
	--retries 5 --timeout 60 \
	--target "$site_packages/skanllm-python" '.[pdf]' 'PySide6_Essentials>=6.8,<7'
python3 -m pip install --break-system-packages --ignore-installed --no-deps \
	--retries 5 --timeout 60 \
	--target "$site_packages/skanllm-python" './packages/skanllm-qt'
printf '%s\n' skanllm-python > "$site_packages/skanllm-python.pth"

# ONNX Runtime C library for the local PaddleOCR and Pleias engines (Python
# wheels lag behind the Arch Python version, the C API does not).
ort_version=1.26.0
ort_sha=1254da24fb389cf39dc0ff3451ab48301740ffbfcbaf646849df92f80ee92c57
ort_tar=/tmp/onnxruntime-linux-x64-$ort_version.tgz
curl -fsSL \
	"https://github.com/microsoft/onnxruntime/releases/download/v$ort_version/onnxruntime-linux-x64-$ort_version.tgz" \
	-o "$ort_tar"
printf '%s  %s\n' "$ort_sha" "$ort_tar" | sha256sum -c -
ort_dir=/tmp/onnxruntime-linux-x64-$ort_version
rm -rf "$ort_dir"
tar -xzf "$ort_tar" -C /tmp
install -d "$site_packages/skanllm-python/_ort/lib"
cp -a "$ort_dir/lib/libonnxruntime.so"* "$site_packages/skanllm-python/_ort/lib/"
cp -a "$ort_dir/lib/libonnxruntime_providers_shared.so" "$site_packages/skanllm-python/_ort/lib/" 2>/dev/null || true
rm -f "$ort_tar"

scripts/package_appimage.sh
