#!/usr/bin/env bash
# Moves `latest` of the server's images to a commit's (.github/workflows/deploy.yml).
#
#   promote-images.sh plan <commit>    says what would move, and which environment it needs
#   promote-images.sh apply <commit>   moves it
#
# An image whose content is the one already live is left alone, so its service does not restart.
# An older commit never replaces a newer one, unless ROLLBACK=true. New migrations need
# MIGRATIONS_APPROVED=true to apply. Going back past a migration is refused: the database stays
# migrated, and the worker does not run on a schema newer than its own.
set -euo pipefail

mode=$1 commit=$2
registry=ghcr.io/sap1k
images=(obehy obehy-worker obehy-web)
migrations=src/obehy/release/migrations

say() { echo "$*" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"; }
fail() { say "$*"; exit 1; }
output() { echo "$1" >>"${GITHUB_OUTPUT:-/dev/null}"; }

label() { # <image> <label>: empty without the label, an error without the image
    docker buildx imagetools inspect "$1" --format '{{json .Image}}' |
        jq -r --arg key "$2" '[.. | objects | .Labels? // empty | .[$key] // empty] | first // ""'
}

migrations_of() { git ls-tree -r --name-only "$1" -- "$migrations" | sort; }

[[ $commit =~ ^[0-9a-f]{40}$ ]] || fail "Not a full commit SHA: $commit"
git merge-base --is-ancestor "$commit" origin/main || fail "$commit is not on main"

moving=()
for image in "${images[@]}"; do
    content=$(label "$registry/$image:sha-$commit" cz.obehy.content)
    [ -n "$content" ] || fail "$image:sha-$commit has no content label: built before automatic deploys"
    live=$(label "$registry/$image:latest" org.opencontainers.image.revision)
    if [ "$content" = "$(label "$registry/$image:latest" cz.obehy.content)" ]; then
        say "- $image: unchanged"
    elif [ "${ROLLBACK:-false}" != true ] && [ "$live" != "$commit" ] &&
        git merge-base --is-ancestor "$commit" "$live" 2>/dev/null; then
        say "- $image: already newer (${live:0:7})"
    else
        say "- $image: ${live:0:7} -> ${commit:0:7}"
        moving+=("$image")
    fi
done
if [ ${#moving[@]} -eq 0 ]; then
    output move=false
    exit
fi

# The database has the migrations of the server image that is live. Its commit may be gone from
# main's history (a force push), but GitHub still has it.
live=$(label "$registry/obehy:latest" org.opencontainers.image.revision)
git cat-file -e "$live^{commit}" 2>/dev/null || git fetch --quiet origin "$live" ||
    fail "The live commit $live is unknown: cannot compare migrations"
before=$(migrations_of "$live") after=$(migrations_of "$commit")
missing=$(comm -23 <(echo "$before") <(echo "$after"))
new=$(comm -13 <(echo "$before") <(echo "$after"))
[ -z "$missing" ] || fail "Refused: the database already has $(basename -a $missing | tr '\n' ' ')"

environment=production
if [ -n "$new" ]; then
    environment=production-migrations
    say "New migrations: $(basename -a $new | tr '\n' ' ')"
fi
output move=true
output "environment=$environment"
[ "$mode" = apply ] || exit 0

[ -z "$new" ] || [ "${MIGRATIONS_APPROVED:-false}" = true ] || fail "The new migrations are not approved"
for image in "${moving[@]}"; do
    docker buildx imagetools create --tag "$registry/$image:latest" "$registry/$image:sha-$commit"
done
say "Live: ${moving[*]}"
