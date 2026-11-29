#!/bin/sh
set -eu

version=1.5.0
archive=caesiumclt-v$version-x86_64-unknown-linux-musl.tar.gz
sha256=215a9e9ecde54d1ca5701ee0299d0916aa0a153b8ecd63ca0e832c8efdca2cd5
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' 0 HUP INT TERM

curl -fsSL \
	"https://github.com/Lymphatus/caesium-clt/releases/download/v$version/$archive" \
	-o "$tmp/$archive"
printf '%s  %s\n' "$sha256" "$tmp/$archive" | sha256sum -c -
tar -xzf "$tmp/$archive" -C "$tmp"
install -Dm755 \
	"$tmp/caesiumclt-v$version-x86_64-unknown-linux-musl/caesiumclt" \
	/usr/bin/caesiumclt
install -Dm644 \
	"$tmp/caesiumclt-v$version-x86_64-unknown-linux-musl/LICENSE.md" \
	/usr/share/licenses/caesiumclt/LICENSE.md
