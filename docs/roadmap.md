# Roadmap

Gap ids and their state are in [gaps.md](gaps.md). Each step adopts library releases as they land
([design](design.md#library-hooks-wanted)).

## Acceptance programs

Self-built ACME test programs for the protection tasks (a cruncher with a decrypt stage, code
in screen RAM and under I/O with a stack-keyed decrypt, a double-IRQ raster with a CIA2 NMI, a
KERNAL `OPEN` to device 8), committed with their expected listings. Those a gap still blocks are
marked expected to fail, naming the gap.

## Without new run facts

- **Library code under the app (P3, P9, P4, D11):** `--roms`, `--space 1541/1571/1581` and
  `--copy` from dejennings 0.2.0.
- **Identification (P15, D10):** packer and cruncher signatures, and exomizer streams
  unpacked statically by pydexomizer.

## With vagrant-moses track media

- **Disks (P6b, P7, P8):** done: a run from a disk image has that disk in drive 8, more drives
  by `--drive` (P6a, awhbitahl 0.8.3 `drives=`), and what each drive ran, uploaded `M-W`/`M-E`
  code included, in awhbitahl `Facts.drives` (P6b). Next: that code listed in the drive's own
  space through `FrontEnd.spaces` (P9), once awhbitahl gives each drive's RAM; a track map in
  `info`.

## Later

- **Output (D5, D6, D9, G8):** a project file with comments and labels, label export, KickAss,
  64tass and ca65 with proven round trips, HTML and `dot`, symbols in.
- **Front ends (G4, G5, G6, G7):** a live listing, a VICE binary-monitor client and server, a DAP
  adapter.
- **Proof-backed queries (G9).**
- **Media (P10, P13, P18):** tape, CRT cartridges, a VIC picture.
- **Layouts (D7, D8, P19).**
