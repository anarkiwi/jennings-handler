# Roadmap

Gap numbers refer to the dejennings survey (D1-D13 are disassembler gaps, G1-G10 debugger gaps).

## After 0.1.0

- **Library hooks** ([design](design.md#library-hooks-wanted)): adopt each one as it lands.
  Free-running observed facts with interrupts are D3.
- **Coverage listings:** awhbitahl's `Listing` and `cover_sites` move here.
- **Debugger (G1-G4, G9, G10):** a session engine over the vagrant-moses machine: breakpoints,
  watchpoints with conditions, clone-based reverse stepping, a live listing fed by observed
  facts, proof-backed queries and a profiler.
- **VICE (G5, G6):** a VICE binary-monitor client (display, drives, real ROMs), and a
  binary-monitor server on the machine.
- **DAP (G7):** a VS Code adapter over the session engine.
- **Comments and project files (D5):** annotations, data types, named extents, entries and
  labels saved and reloaded; label export (VICE `.vs`, ACME, KickAss).
- **Assembler dialects (D6):** KickAss, 64tass and ca65, each with its round trip proven in CI.
- **Unpacking (D4):** run a depacker until it executes the bytes it wrote, then disassemble the
  snapshot.
- **CRT cartridges (D2):** ROML/ROMH banks once vagrant-moses maps them.
- **Navigable output (D9), identification (D10), MCP surface (D12)**, presented by the app.
