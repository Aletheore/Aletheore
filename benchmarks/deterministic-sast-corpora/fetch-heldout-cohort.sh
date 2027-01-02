#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
dest=${1:-"${TMPDIR:-/tmp}/aletheore-sast-heldout-2026-12-22"}
mkdir -p "$dest"

while read -r language name url sha; do
    case "$language" in ""|\#*) continue ;; esac
    target="$dest/$name"
    if [ ! -d "$target/.git" ]; then
        git clone --quiet --depth=1 --no-checkout "$url" "$target"
    fi
    git -C "$target" fetch --quiet --depth=1 origin "$sha"
    git -C "$target" checkout --quiet --detach "$sha"
    actual=$(git -C "$target" rev-parse HEAD)
    [ "$actual" = "$sha" ] || {
        printf 'checkout mismatch for %s: expected %s, got %s\n' "$name" "$sha" "$actual" >&2
        exit 1
    }
done < "$script_dir/heldout-public-repositories-2026-12-22.lock"

printf 'Fetched 13 pinned public repositories into %s\n' "$dest"
