#!/bin/sh
# Run check.sh (or the command given) on this checkout inside the CI test image.
set -e
root=$(cd "$(dirname "$0")/.." && pwd)
image=${JH_TEST_IMAGE:-jennings-handler:test}
docker image inspect "$image" >/dev/null 2>&1 ||
    docker build -f "$root/docker/Dockerfile" --target test -t "$image" "$root"
[ $# -gt 0 ] || set -- ./check.sh --fixture-required -m "not local_hvsc"
exec docker run --rm -e PYTHONDONTWRITEBYTECODE=1 -v "$root:/src" -w /src "$image" \
    sh -c '"$@"; status=$?; rm -rf .coverage .coverage.* .pytest_cache
        find . -xdev -user 0 -exec chown -h "$(stat -c %u:%g .)" {} +; exit $status' sh "$@"
