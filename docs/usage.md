# Usage

`jennings-handler COMMAND IMAGE [options]` runs a dejennings command on any input. The commands
are `dis`, `xref`, `find`, `info`, `hex` and `trace`, with every dejennings option (dejennings
docs/api.md, *CLI*). `jennings-handler COMMAND --help` lists both option sets.

## Inputs

| Input | Read by | Entries and banks |
|---|---|---|
| `.sid` (PSID/RSID, v1-v5) | pypsid `SidFile` | init (the load address when 0) and play (when not 0). A PSID takes the `$01` sidplayfp's driver banks in at each address (vagrant-moses `c64.psid_iomap`). An RSID takes `$37`. An RSID at `$0801` without init is a BASIC program entered at its `SYS` line |
| PRG, VICE snapshot (`.vsf`), 64 KiB dump, `PATH@ADDR` | dejennings `load` | the BASIC `SYS` target, or the snapshot's PC |
| zip, gzip, D64/D71/D81, T64, PC64 `.p00`, nested in any order | vagrant-moses `media.iter_prgs` | those of the file inside |

The header fields of a `.sid` go to `info`. They are the name, author, released, load, init,
play, songs, start song, version, clock, SID addresses and SID models.

`--file NAME` picks the file inside a container. NAME can be the file's path in the container,
its name, or a shell pattern of either. A container holding one file needs no `--file`. With
`--base` or `--kind`, the bytes are read as given and containers are not opened.

## `--run`

`--run` runs the program free on a booted C64 (vagrant-moses' machine with the real ROMs,
interrupts and I/O), observed by awhbitahl's `freerun`, before disassembling it:

- **A `.sid`:** for each song (`--song N`, repeatable; default every song), init is called
  with the song's number under the `$01` of its entry, then play once a frame for
  `--frames N` frames (default 3000). A PSID runs with the VIC and CIA interrupts masked, as
  under a PSID driver. An RSID runs its own interrupts.
- **A PRG:** from its BASIC `SYS` target, or an `--entry`, for `--frames` frames.
- **A VICE snapshot:** resumed with its registers and `$00`/`$01`, for `--frames` frames.

The run needs the C64 ROMs (vagrant-moses `roms`); without them `--run` fails with the reason.
The observed facts (executed starts, transfers, opcodes fetched at each start, the addresses
each instruction read or stored, and interrupt entries) are dejennings' oracle. For a `.sid`
with a play address, play is also certified from every song's start state (awhbitahl
`provenance.starts`, `facts.certify`). darc-cyty's layout of the certified facts gives its
presentation extents (`Layout.extents`) to dejennings, so the tables play reads are listed as
data rows with their strides and split word tables. When play can't be certified, the reason
goes to stderr and the listing has no extents. `--run` gives the facts itself, so it can't be
combined with `--facts`.

## Coverage listings

`jennings_handler.listing.Listing.disassemble(mem, entries, cov=None, ranges=(), resolve=False,
tables=(), names=None, inside=None)` writes a 6502 listing with a `.jcov` sidecar for
awhbitahl's coverage.py plugin (awhbitahl docs/coverage.md, *Reporting*):

```python
from jennings_handler.listing import Listing
from awhbitahl.coverage.report import write_data

listing = Listing.disassemble(mpu.memory, [0x0800], mpu.cov, ranges=[(0x0800, 0x0FFF)])
listing.write("prog.s")                       # prog.s + prog.s.jcov
write_data(mpu.cov, "prog.s")                 # .coverage-6502
```

It is dejennings' recursive descent (`dejennings.descend`) rendered by `dejennings.text`, with
the sidecar built from its rows. `listing.descended` gives the dejennings `Listing` itself.

- Descent starts from the entry points, every executed address, and the targets of
  `cov.edges` and `cov.entries`, so code reached only through `JMP (ind)` or RTS dispatch is
  listed. The coverage map is the descent's oracle (`listing.oracle`): executed starts, dynamic
  edges, interrupt entries, and the bytes read and written. `listing.facts_oracle` is the oracle
  of awhbitahl's observed `trace.Facts`.
- Every entry is taken with all RAM (`$01` = `$30`), as the coverage CPU sees memory.
- A branch side dejennings proves unreachable (cloudchaymber) is left out of the arcs.
- Executed instruction starts are always listed, even when they overlap. Statically found
  starts that overlap listed bytes are dropped.
- Bytes inside `ranges` that no instruction covers become non-executable `.byte` rows.
- `names={address: name}` override dejennings' labels. `inside=[(lo, hi)]` limits static
  descent to instructions wholly inside those inclusive spans.
- `resolve=True` also decodes code reached only through table entries a run never took
  (dejennings' resolution on `cloudchaymber.vsa.resolve`); `listing.resolved` holds those
  `[[transfer, target]]`. It is opt-in because an unbounded index can find a valid-looking
  target in data the run never touched.
- `tables=[(lo, hi, n, stride, high)]` decodes from the words of each split table and keeps its
  bytes as data (`cloudchaymber.vsa.resolve.split_table`).

`python -m jennings_handler.sites STATE --pc ENTRY ADDR... [--calls N] [--around BYTES]` lists,
for a RAM dump, the instructions of an entry's calls that load or store each address (awhbitahl
`segments.cut`), each disassembled with the bytes after it.
