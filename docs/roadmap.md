# Roadmap

The [gap register](gaps.md) records shipped capabilities and their limits.
The remaining recognition work covers D10, P10 and P15. The debugger
extensions below build on the delivered G7 adapter.

## Recognition and recovery

- **D10 and P15 · Executable packers.** Start with an unrecognised PRG
  whose original payload is known. Check the [supported formats](recovery.md)
  before adding a recogniser. Require evidence specific to the loader or
  stream, byte-exact recovery at the expected address and rejection of
  truncated inputs and unrelated programs with similar stubs.
- **P15 · Custom loaders.** Test [observed recovery](recovery.md#custom-loaders)
  with adjacent workspace writes and payloads split across RAM. Use the
  [stage evidence](extract.md) to distinguish executed ranges from other
  stores. Report uncertain boundaries and keep unknown loaders unnamed.
  Check the recovered ranges against the fixture's original bytes.
- **P10 · Tape loaders.** Select an unidentified TAP with known block
  contents. Add format decoding in vagrant-moses and expose the evidence
  through the handler. Verify the block contents and destination, then
  check that corrupt blocks cannot establish the family.

Extend the [acceptance programs](acceptance.md) with self-written fixtures
where possible. Keep a negative case for each new family. An assembly
round trip checks that the listing preserves the extracted bytes. Checking
the original payload separately catches extraction errors.

## Debugger extensions

[Source breakpoints and multi-frame stacks](dap.md) are available.
The [VS Code smoke test](vscode-test.md) exercises both across native restore.

- **Long-lived calls.** Preserve an active caller beyond the recent
  instruction history. Test a long callee interrupted before a checkpoint,
  then restore and reverse-step. Reject frames with overwritten return slots.
- **Source locations by CPU and mapping.** Distinguish drive code and
  cartridge banks that share a C64 address. Verify that a source breakpoint
  stops only in the selected mapping and that frames and disassembly agree.
