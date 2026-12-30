#!/bin/sh
# The local release gate runs on hash-verified library inputs.
set -eu
export FIXTURECACHE_OFFLINE=1 OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
python -c 'from vagrant_moses import roms
from pysidtracker.roms import poweron_writes
if not roms.roms_available() or poweron_writes() is None:
    raise SystemExit("C64 ROMs and power-on data must be available locally")'
exec python -m pytest tests/test_player.py -m local_hvsc --fixture-required -q
