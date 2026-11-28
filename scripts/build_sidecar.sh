#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
target=$(uname -m)-unknown-linux-gnu
output="$root/desktop/src-tauri/binaries/skanllm-web-$target"

mkdir -p "${output%/*}"
cat > "$output" <<'EOF'
#!/bin/sh
exec python3 -m skanllm "$@"
EOF
chmod +x "$output"
echo "Sidecar launcher: $output"
