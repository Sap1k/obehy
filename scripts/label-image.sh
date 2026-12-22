#!/usr/bin/env bash
# Labels a built image with its commit and with a hash of what it is made of: the files in <inputs>
# (git pathspecs) and the distribution's packages. promote-images.sh compares the hashes.
# Usage: label-image.sh <built image> <new name> <commit> <inputs>
set -euo pipefail
set -f # the inputs hold patterns for git, not for the shell

built=$1 name=$2 commit=$3
read -ra inputs <<<"$4"

files=$(git ls-files -s -- "${inputs[@]}")
packages=$(docker run --rm --entrypoint sh "$built" -c \
    'if command -v dpkg-query >/dev/null; then dpkg-query -W; else apk info -v; fi' | sort)
[ -n "$files" ] && [ -n "$packages" ]
content=$(printf '%s\n' "$files" "$packages" | sha256sum | cut -c1-16)

# The `default` builder sees the images of the local Docker.
echo "FROM $built" | docker buildx build --builder default --quiet --tag "$name" \
    --label "org.opencontainers.image.source=https://github.com/Sap1k/obehy" \
    --label "org.opencontainers.image.revision=$commit" \
    --label "cz.obehy.content=$content" -
echo "$name: content $content"
