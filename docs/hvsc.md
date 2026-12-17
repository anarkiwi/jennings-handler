# HVSC sample check

`tools/hvsc_sample.py [--hvsc ROOT] [-n N] [--seed S] [-j J] [--out DIR]` draws `N` `.sid` files
from `ROOT` (default `/scratch/datasets/hvsc/C64Music`) by seed `S`, using `J` worker processes.
For each tune it checks:

- `sid`: pypsid rewrites the file byte for byte;
- `load`: `jennings_handler.load` reads it;
- `descend` and `linear`: dejennings' ACME source of the listing reassembles to the loaded bytes
  (`dejennings.roundtrip`).

Each tune is one JSON line in `DIR/seedS-nN.jsonl` (default `out/hvsc/`, gitignored). The line
holds each check's outcome, the time each listing took and its instruction count. The tool
prints a count of each outcome and exits 1 if any check failed. A failure is a bug to fix, in
the library that owns the step. It is never a tune to exclude. The check runs locally only:
HVSC is not part of this repository or of CI.
