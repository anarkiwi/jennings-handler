# jennings-handler

The C64 reverse-engineering app. It loads any C64 file, optionally runs it for facts, debugs it
on vagrant-moses' machine, and disassembles it with
[dejennings](https://github.com/anarkiwi/dejennings). It composes library calls only: dejennings
(disassembly), pypsid (`.sid`), vagrant-moses (machine, memory map, disk, tape and cartridge
media),
awhbitahl (runs and proofs) and darc-cyty (memory layout), as described in deity-informant's
[docs/stack.md](https://github.com/anarkiwi/deity-informant/blob/main/docs/stack.md).

## Quick start

```
pip install 'jennings-handler[sid]'               # [sid]: JMP slot entries, --songlengths
jennings-handler info tune.sid                    # header, entries, code/data, I/O, SMC
jennings-handler dis game.prg --source --check    # ACME source, round trip proven
jennings-handler dis release.zip --file "GAME*"   # a file inside a zip, D64/D71/D81, T64, P00, .gz
jennings-handler dis tune.sid --run               # observed facts as the oracle, darc-cyty extents
jennings-handler dis tune.sid --run --songlengths Songlengths.md5   # observe and certify HVSC lengths
jennings-handler dis tune.sid --run --workers auto      # certify the songs in parallel threads
jennings-handler why tune.sid side:1016-1018 --frames 1
jennings-handler ask tune.sid fact:load:100D:1027
jennings-handler dis tune.sid --run --synth --save run-a
jennings-handler diff run-a run-b
jennings-handler sidtrace tune.sid edit.sid --frames 100
jennings-handler dis packed.prg --run --frames 100                  # the run's end state, decoded
jennings-handler dis packed.prg --run --frames 100 --stages         # one listing per stage
jennings-handler where packed.prg A9 03 --at stage=1 --at end       # a value's addresses per cut
jennings-handler who-writes packed.prg 0400-0407 --at unpacked      # last writer of each byte
jennings-handler dis game.prg --run --keys '50:RUN\r' --joy 200:2:up,fire --restore 300  # inputs
jennings-handler dis game.d64 --run --drive 9:1571   # disk in drive 8, empty 1571 as 9, drive code listed
jennings-handler dis cart.crt                      # bank 0, then each bank as romlN/romhN
jennings-handler dis cart.crt --run --frames 100   # run from its reset, each bank with its own facts
jennings-handler dis game.tap --run --frames 1500   # LOAD, PLAY, RUN in the datasette; the end state
jennings-handler debug cart.crt --do "break 8009; run; cart; back"   # attached and reset
jennings-handler debug game.tap --keys '0:LOAD\r' --do "run 100f; tape play; run 1000f"
jennings-handler dis game.tap --file "GAME*"           # a KERNAL file on the tape
jennings-handler disk list game.d64 --json
jennings-handler disk create demo.d81 intro.prg game.prg
jennings-handler tracks game.scp                     # track map: killer, weak, non-standard tracks
jennings-handler tracks game.d81                     # a 1581 disk's map per cylinder and head
jennings-handler tracks game.d81 --compare copy.d81 --json
jennings-handler survey disks/ --out survey --workers auto
jennings-handler xref snapshot.vsf --io
jennings-handler find dump.bin@0801 EE 20 D0 --dis
jennings-handler debug game.prg --do "break 0810; run; regs; back; who d020; profile"
jennings-handler debug game.d64 --do "cpu 8; break 0500; run; step; back"   # a drive's CPU
jennings-handler debug --connect 127.0.0.1:6502 --do "until 1000; regs; history 64 run.npy"
jennings-handler debug --vice game.d64 --do "until 0810; display frame.png"
jennings-handler history-diff run.npy reference.npy
jennings-handler debug game.prg --chord 30:3:SHIFT+A --do "screen info; bus game.bus 10"
jennings-handler history-diff --bus game.bus vice.bus
jennings-handler tape analyse game.tap
jennings-handler tape extract game.tap --out programs
jennings-handler debug game.prg --reu data.reu --do "reu dis 1 1000 10ff"
jennings-handler serve game.prg --port 6502          # a VICE binary-monitor server, until QUIT
```

```python
import jennings_handler as jh
import dejennings as dj

img = jh.load("disk.d64", file="TUNE")            # a dejennings Image with its entries
print(dj.text(dj.descend(img)))
```

## Documentation

- [Proof queries, run snapshots and SID traces](docs/analysis.md)
- [Scriptable predicates and SID reduction](docs/ask-reduce.md)
- [docs/usage.md](docs/usage.md): inputs, commands, options, `--run`, `where` and `who-writes`,
  coverage listings, `debug` and `serve`.
- [docs/design.md](docs/design.md): what each library gives, and the library hooks the app is
  waiting for.
- [docs/gaps.md](docs/gaps.md): the gaps to a first-choice RE tool, with owner and state.
- [docs/roadmap.md](docs/roadmap.md): what comes next.
- [docs/acceptance.md](docs/acceptance.md): the copy-protection acceptance programs and the gaps
  they wait on.
- [docs/hvsc.md](docs/hvsc.md): the HVSC sample check.

## Development

```
pip install -e '.[dev,sid]'
./check.sh
```

`check.sh` runs black, pylint, pysayme in behaviour mode, and the tests with coverage. CI runs
it in `docker/Dockerfile` for Python 3.12 and 3.13, with the C64 ROMs fetched and verified at
build time and exomizer built from source. The tests build their programs, `.sid` files and
containers themselves. This repository contains no tune or ROM bytes.
