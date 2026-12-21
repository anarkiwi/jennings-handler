# Acceptance programs

`tests/test_acceptance.py` runs self-written copy-protection programs through the app and
asserts what a reverser needs from each. The ACME sources are in `tests/fixtures/c64prot`; the
tests build them with jennings' ACME (`tests/c64prot.py`), each after the BASIC `SYS` stub
`stub.a`.

| Program | What it does | Build |
|---|---|---|
| `t1_xor.a` | an XOR decrypt stage writes a payload to `$C000` and jumps to it; the payload installs a raster IRQ through `$0314` | the payload XORed with `$5A`; also wrapped by `exomizer sfx basic` |
| `t2_iec.a` | KERNAL `OPEN 15,8,15,"I"`, then stores ST and the flags: `$80` without a drive, 0 with one | as is; also inside a D64, run with its drive 8 |
| `t3_tricks.a` | copies code to screen RAM `$0400` and to RAM under I/O at `$D000` (`$01=$34`) and calls it; decrypts a block with the `TSX` stack pointer as key; `LAX`, `SAX`, `DCP`, `ANC` | the block XORed with `$FD` |
| `t4_raster.a` | `$01=$35`, a double IRQ through `$FFFE` swapping handlers, a `CMP $D012` stabiliser, a CIA2 timer NMI through `$FFFA` | as is |
| `jam.a` | stores, then a `JAM` | as is |
| `drive_mw.a` | opens drive 8's command channel and sends `M-W`, putting drive code at `$0500` that stores a marker at `$0510`, then `M-E` `$0500` | inside a D64, run with its drive 8 |
| `inputs.a` | KERNAL `GETIN` stores a typed key at `$C000`, joystick 2 fire stores at `$C001`, and its NMI through `$0318` (RESTORE) counts at `$C002` | as is |

## Starfall

[Starfall](starfall.md) exercises live unpacking, byte-exact ACME recovery,
sprite movement, undocumented opcodes and a self-modifying SID player in
`tests/test_starfall.py`. All acceptance assertions are expected to pass with
the dependencies below.

## A Mind Is Born

[One byte, two chips](mind.md) checks the original PRG against its pinned
digest, exercises the debugger and compares `display` and `why` pixel records.
CI sets `MIND_PRG=fetch` inside the disposable test container. For a local
test, set `MIND_PRG` to the original file or use `fetch` to retrieve it.
The synthetic watchpoint and program display tests need no external demo.

## Requirements

The tests skip without the C64 ROMs (vagrant-moses `roms`), the drive tests without the drive
DOS ROMs, and the exomizer case skips without
an `exomizer` on the path or in `$EXOMIZER`. `docker/Dockerfile` builds exomizer in its own stage
and fetches the SHA-256-verified C64 and drive ROMs into the image's `$VAGRANT_MOSES_ROMCACHE`, so CI runs all
of them. No ROM bytes are committed.
