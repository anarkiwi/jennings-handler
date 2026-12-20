# Roadmap

Gap ids and their state are in [gaps.md](gaps.md). Each step adopts library releases as they land
([design](design.md#library-hooks-wanted)).

## Acceptance programs

Self-built ACME test programs for the protection tasks (a cruncher with a decrypt stage, code
in screen RAM and under I/O with a stack-keyed decrypt, a double-IRQ raster with a CIA2 NMI, a
KERNAL `OPEN` to device 8), committed with their expected listings. Those a gap still blocks are
marked expected to fail, naming the gap.

## Identification (P15, D10)

[Static identification](usage.md#identify-players-and-packed-programs) covers SIDId player
signatures, Exomizer mem streams and the BASIC SFX stub. Extend recognition to other
packer families and tape loaders with format-specific evidence and negative fixtures.

## Later

- **Output (D5, D6, D9, G8):** a project file with comments and labels, label export, KickAss,
  64tass and ca65 with proven round trips, HTML and `dot`, symbols in.
- **Front ends (G4, G5, G7):** a live listing, a VICE binary-monitor client, a DAP adapter.
- **Media (P10, P13, P18):** loader-family identification, listing a freezer's Ultimax handler at `$E000`, a VIC
  picture.
- **Layouts (D7, D8):** extend straight-line return-frame handling to data-dependent
  routines and recover semantic data types from the observed extents available under P19.
