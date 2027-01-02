#!/bin/sh
set -eu
download() {
  repo="$1"; rev="$2"; dir="$3"; manifest="$4"
  mkdir -p "$dir"
  while read -r sha name; do
    target="$dir/$name"
    mkdir -p "$(dirname "$target")"
    if [ -f "$target" ] && printf '%s  %s\n' "$sha" "$target" | sha256sum -c - >/dev/null; then continue; fi
    echo "Downloading $repo/$name"
    curl --fail --location --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 --speed-limit 1024 --speed-time 90 -C - -o "$target.part" "https://huggingface.co/$repo/resolve/$rev/$name?download=true"
    printf '%s  %s\n' "$sha" "$target.part" | sha256sum -c -
    mv "$target.part" "$target"
  done < "$manifest"
}
download sync-strata/Balt-v2-M d0f6844e0caf13404b7c6a5b02d73f964b6741d3 /models/balt-v2-m /scripts/balt-v2-m.SHA256SUMS
download sync-strata/Balt-v2-shared 43c7d46b9bba31746cfecc83f26d92edc84ff300 /models/balt-v2-shared /scripts/balt-v2-shared.SHA256SUMS
touch /models/.balt-v2-verified
