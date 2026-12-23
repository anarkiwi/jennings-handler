#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p build
root=$(mktemp -d "$PWD/build/vscode-test.XXXXXX")
runtime=$(mktemp -d /tmp/vscode-jennings.XXXXXX)
export XDG_RUNTIME_DIR="$runtime"
trap 'rm -rf "$root" "$runtime"' EXIT
mkdir "$root/workspace"
python3 - "$root/workspace" <<'PY'
import sys
from pathlib import Path
from jennings import acme

directory = Path(sys.argv[1])
source = """*=$1000
ldx #0
loop inx
stx $0400
jsr sub
jmp loop
sub lda $0400
rts
"""
code, _ = acme.assemble(source)
(directory / "demo.acme").write_text(source, encoding="utf8")
(directory / "demo.prg").write_bytes(b"\x00\x10" + code)
PY
timeout 90 "${CODE:-code}" --wait --disable-extensions --disable-workspace-trust --disable-gpu \
    --skip-welcome --skip-release-notes --disable-updates --disable-telemetry \
    --user-data-dir="$root/profile" --extensions-dir="$root/extensions" \
    --extensionDevelopmentPath="$PWD/vscode" --extensionTestsPath="$PWD/vscode/test/smoke.js" \
    "$@" "$root/workspace"
test -s "$root/workspace/passed"
cat "$root/workspace/passed"
