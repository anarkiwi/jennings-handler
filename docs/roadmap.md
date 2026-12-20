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

- **Track map (P8):** a track map in `info` from vagrant-moses track statistics. Disks are
  done: a disk image's own drive 8, `--drive` for 1541, 1571 and 1581 units (P6a, P7), what
  each drive ran (P6b), uploaded drive code listed in the drive's space (P6, P9), and each
  drive's CPU debugged in `debug` (G11).

## Later

- **Output (D5, D6, D9, G8):** a project file with comments and labels, label export, KickAss,
  64tass and ca65 with proven round trips, HTML and `dot`, symbols in.
- **Front ends (G4, G5, G6, G7):** a live listing, a VICE binary-monitor client and server, a DAP
  adapter.
- **Proof-backed queries (G9).**
- **Media (P10, P13, P18):** tape, CRT cartridges, a VIC picture.
- **Layouts (D7, D8, P19).**
