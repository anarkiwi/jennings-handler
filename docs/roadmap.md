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

## Later

- **Output (D5, D6, D9, G8):** a project file with comments and labels, label export, KickAss,
  64tass and ca65 with proven round trips, HTML and `dot`, symbols in.
- **Front ends (G4, G5, G7):** a live listing, a VICE binary-monitor client, a DAP adapter.
- **Media (P10, P13, P18):** runs of a cartridge or tape (awhbitahl#56), the cartridge banks
  vagrant-moses' native recorders now carry in those runs' facts and copies, loader-family
  identification, a VIC picture.
- **Layouts (D7, D8, P19).**
