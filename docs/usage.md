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

`--run` runs the program on awhbitahl before disassembling it:

- **A `.sid`:** for each song (`--song N`, repeatable; default every song), init is called
  with the song's number, then `--frames N` play calls (default 3000).
- **A PRG or snapshot:** one call from its entry, for `--frames` frames' worth of cycles at the
  file's clock. Interrupts and devices are not run yet ([roadmap](roadmap.md)).

The observed facts (awhbitahl `trace.collect`) give their executed starts and transfers to
dejennings as its oracle. For a `.sid` with a play address, play is also certified from every
song's start state (awhbitahl `provenance.starts`, `facts.certify`). darc-cyty's layout of the
certified facts (`extents.layout`) then gives each memory object to dejennings as an `Extent`,
so the tables play reads are listed as data rows. When play can't be certified, the reason
goes to stderr and the listing has no extents. `--run` gives the facts itself, so it can't be
combined with `--facts`.
