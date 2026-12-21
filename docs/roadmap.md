# Roadmap

The [gap register](gaps.md) tracks ownership and delivered capabilities.
The [acceptance programs](acceptance.md) exercise unpacking, interrupts,
drive uploads, memory mapping and timed inputs.

## Recognition and listings

- **D10, P10, P15** — Extend [identification](usage.md#identify-players-and-packed-programs)
  to more self-extracting packers and tape loaders. Require format-specific
  evidence and negative fixtures for each family.
- **D13** — Integrate unreachable-code and resolution replay evidence from
  dejennings, along with BASIC and KERNAL routine names and RAM vectors.
- **D6** — Add Kick Assembler, 64tass and ca65 source output in dejennings.
  Assemble each dialect in CI and compare the resulting bytes with the input.
  [Label export](usage.md#live-disassembly-and-symbols) already supports Kick Assembler.

## Analysis and debugging

- **D7** — Extend [inline data recovery](usage.md#inline-data-after-jsr)
  where a callee has multiple possible paths. Preserve fallthrough when the
  continuation cannot be established.
- **D8** — Associate individual CPU accesses with the active VIC-II layout.
  [Raster evidence](usage.md#raster-evidence-in-program-listings) already
  records the roles of fetched bytes across layout changes.
- **G7** — Expose debugger sessions to VS Code through the Debug Adapter Protocol.
  The [VICE client](usage.md#vice-and-native-monitor-sessions) and
  [monitor server](usage.md#serving-the-machine) are available today.
