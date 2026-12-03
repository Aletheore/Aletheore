#!/bin/sh
# Clone every benchmark repo at its pinned commit into ${1:-$HOME/dev/callbench/repos}.
dest="${1:-$HOME/dev/callbench/repos}"
mkdir -p "$dest"
while read -r name url sha; do
  [ -d "$dest/$name/.git" ] || git clone -q "$url" "$dest/$name"
  git -C "$dest/$name" checkout -q "$sha" || echo "cannot check out $name at $sha"
done < "$(dirname "$0")/repos.lock"
