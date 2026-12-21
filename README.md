# jennings-handler

Reverse-engineer Commodore 64 programs, SID tunes and media. Disassemble 6510 code,
follow a running program through unpacking, and trace memory writes back to their instructions.

```sh
pip install 'jennings-handler[sid]'  # Linux, Python 3.12+
jennings-handler info game.prg --identify
jennings-handler dis game.prg --source --check > game.a
jennings-handler dis game.prg --run --frames 100 --stages
```

[![Starfall replay showing live unpacking, self-modifying SID code and a one-byte sprite speed patch](docs/starfall.png)](docs/starfall.md)

[Reproduce the Starfall demo](docs/starfall.md) · [Game source](docs/examples/starfall.a)

[A Mind Is Born · one byte, two chips](docs/mind.md) — Trace a 256-byte intro from
stack graphics to shared SID and VIC-II writes and three instructions at one address.

## Workflows

| Task | Guide |
|---|---|
| Open a PRG, snapshot, cartridge or archive | [Inputs](docs/usage.md#inputs) · [Identify players and packers](docs/usage.md#identify-players-and-packed-programs) |
| Recover unpacked code and track changes | [Run and stages](docs/usage.md#--run) · [Search memory and find writers](docs/usage.md#queries-over-the-run) |
| Explore a listing | [Linked HTML and graphs](docs/usage.md#linked-listings-and-graphs) · [Symbols and annotations](docs/usage.md#live-disassembly-and-symbols) |
| Debug the C64 or a drive | [Breakpoints and reverse steps](docs/usage.md#debug) · [Drive CPUs](docs/usage.md#drive-cpus) · [VICE](docs/usage.md#vice-and-native-monitor-sessions) |
| Trace a pixel to code | [Render a frame](docs/usage.md#display-a-vic-ii-frame) · [Inspect VIC-II fetches](docs/usage.md#raster-evidence-in-program-listings) |
| Inspect media and expansion memory | [Disk surveys](docs/usage.md#disk-survey) · [Tracks](docs/usage.md#track-map) · [REU and tape](docs/usage.md#expansion-memory-and-tape-files) |
| Explain behaviour and compare runs | [Proof queries](docs/analysis.md#proof-queries) · [Snapshots](docs/analysis.md#snapshots) · [Scriptable predicates](docs/ask-reduce.md) |
| Analyse SID tunes | [Register traces](docs/analysis.md#sid-register-writes) · [Reduction](docs/ask-reduce.md#reduce-and-replay) · [HVSC checks](docs/hvsc.md) |

## Development

Install with `pip install -e '.[dev,sid]'` and run `./check.sh`.
See the [design](docs/design.md), [acceptance programs](docs/acceptance.md),
[gap register](docs/gaps.md) and [roadmap](docs/roadmap.md).
