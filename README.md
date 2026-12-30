# jennings-handler

Reverse-engineer Commodore 64 programs, SID tunes and media. Disassemble 6510 code,
follow a running program through unpacking, and trace memory writes back to their instructions.

```sh
pip install 'jennings-handler[sid]'  # Linux, Python 3.12+
jennings-handler info game.prg --identify
jennings-handler dis game.prg --source --check > game.a
jennings-handler dis game.prg --run --frames 100 --stages
```

## Workflows

| Task | Guide |
|---|---|
| Open a PRG, snapshot, cartridge or archive | [Inputs](docs/usage.md#inputs) · [Identify players and packers](docs/usage.md#identify-players-and-packed-programs) |
| Recover unpacked code and track changes | [Unpack](docs/recovery.md) · [Run and stages](docs/usage.md#--run) · [Instruction history](docs/analysis.md#instruction-history) · [Search memory and find writers](docs/usage.md#queries-over-the-run) |
| Explore a listing | [Linked HTML and graphs](docs/usage.md#linked-listings-and-graphs) · [Symbols and annotations](docs/usage.md#live-disassembly-and-symbols) |
| Debug the C64 or a drive | [DAP](docs/dap.md) · [Breakpoints and reverse steps](docs/usage.md#debug) · [Drive CPUs](docs/usage.md#drive-cpus) · [VICE](docs/usage.md#vice-and-native-monitor-sessions) |
| Trace a pixel to code | [Render a frame](docs/usage.md#display-a-vic-ii-frame) · [Inspect VIC-II fetches](docs/usage.md#raster-evidence-in-program-listings) |
| Inspect media and expansion memory | [Disk surveys](docs/usage.md#disk-survey) · [Tracks](docs/usage.md#track-map) · [REU and tape](docs/usage.md#expansion-memory-and-tape-files) |
| Explain behaviour and compare runs | [Timeline and comparison](docs/timeline.md) · [Routines](docs/routine.md) · [Proof queries](docs/analysis.md#proof-queries) · [Snapshots](docs/analysis.md#snapshots) · [Scriptable predicates](docs/ask-reduce.md) |
| Analyse SID tunes | [Tables](docs/analysis.md#sid-memory-evidence) · [Access slots and voices](docs/analysis.md#access-slots-and-sid-voices) · [Register traces](docs/analysis.md#sid-register-writes) · [Digi playback and extraction](docs/digi.md) · [Reduction](docs/ask-reduce.md#reduce-and-replay) · [HVSC checks](docs/hvsc.md) |

## Development

Install with `pip install -e '.[dev,sid]'` and run `./check.sh`.
Merge checks include the CI suite (`tools/check_docker.sh`) and the
[offline library suite](docs/analysis.md#local-library-tests) (`tools/check_hvsc.sh`).
See the [design](docs/design.md), [acceptance programs](docs/acceptance.md),
[gap register](docs/gaps.md) and [roadmap](docs/roadmap.md).
