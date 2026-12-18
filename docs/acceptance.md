# Acceptance programs

`tests/test_acceptance.py` runs self-written copy-protection programs through the app and
asserts what a reverser needs from each. The ACME sources are in `tests/fixtures/c64prot`; the
tests build them with jennings' ACME (`tests/c64prot.py`), each after the BASIC `SYS` stub
`stub.a`.

| Program | What it does | Build |
|---|---|---|
| `t1_xor.a` | an XOR decrypt stage writes a payload to `$C000` and jumps to it; the payload installs a raster IRQ through `$0314` | the payload XORed with `$5A`; also wrapped by `exomizer sfx basic` |
| `t2_iec.a` | KERNAL `OPEN 15,8,15,"I"`, then stores ST and the flags | as is; also inside a D64 |
| `t3_tricks.a` | copies code to screen RAM `$0400` and to RAM under I/O at `$D000` (`$01=$34`) and calls it; decrypts a block with the `TSX` stack pointer as key; `LAX`, `SAX`, `DCP`, `ANC` | the block XORed with `$FD` |
| `t4_raster.a` | `$01=$35`, a double IRQ through `$FFFE` swapping handlers, a `CMP $D012` stabiliser, a CIA2 timer NMI through `$FFFA` | as is |
| `jam.a` | stores, then a `JAM` | as is |

## Expected failures

An assertion a gap still blocks is marked
`pytest.mark.xfail(strict=True, raises=AssertionError, reason="P<n>: ...")`, with the gap id from
[gaps.md](gaps.md). When the library release that closes the gap is adopted, the test passes,
strict mode fails the run, and the mark is removed in the same change.

| Gap | Blocked assertion |
|---|---|
| P1 | the `$C000` payload, the `$0400` and `$D000` copies are listed decoded at their run addresses; a jammed run is reported with its PC |
| P2 | the decrypt stage under the exomizer SFX and `t3`'s decrypted block are listed as their own generation |
| P4 | the `$0400` and `$D000` copies are linked to their load-image sources from the run alone (with `--copy` declared they already are) |
| P5 | `--run` names the `$FFFE` handlers `irq` and the `$FFFA` handler `nmi` |
| P6 | `OPEN` from a disk image finds a drive on the serial bus (ST is not `$80`) |

## Requirements

The tests skip without the C64 ROMs (vagrant-moses `roms`), and the exomizer case skips without
an `exomizer` on the path or in `$EXOMIZER`. `docker/Dockerfile` builds exomizer in its own stage
and fetches the SHA-256-verified ROMs into the image's `$VAGRANT_MOSES_ROMCACHE`, so CI runs all
of them. No ROM bytes are committed.
