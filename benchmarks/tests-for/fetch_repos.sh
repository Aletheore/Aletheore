#!/bin/sh
# Clone every pinned repository for the tests-for benchmark.
# usage: ./fetch_repos.sh [DEST]      (default: ~/dev/testsfor-bench/repos)
set -eu
here=$(dirname "$0")
dest=${1:-$HOME/dev/testsfor-bench/repos}
mkdir -p "$dest"
grep -v '^#' "$here/pins.txt" | while read -r name language role url ref; do
    [ -n "${name:-}" ] || continue
    target="$dest/$name"
    if [ -d "$target/.git" ]; then
        echo "$name: already cloned"
        continue
    fi
    echo "$name: cloning $url at $ref"
    git clone --quiet "$url" "$target"
    (cd "$target" && git checkout --quiet "$ref")
done
echo "done: $dest"
