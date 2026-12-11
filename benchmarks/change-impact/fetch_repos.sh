#!/bin/sh
# Clone every benchmark repo, with enough history to sample commits from, at its pinned commit.
# Usage: fetch_repos.sh [DEST]   (default $HOME/dev/change-impact-bench/repos)
dest="${1:-$HOME/dev/change-impact-bench/repos}"
mkdir -p "$dest"
while read -r name url sha; do
  [ -d "$dest/$name/.git" ] || git clone -q --depth 1500 "$url" "$dest/$name"
  git -C "$dest/$name" checkout -q "$sha" || echo "cannot check out $name at $sha"
done < "$(dirname "$0")/repos.lock"
