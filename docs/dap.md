# Debug Adapter Protocol

Configure a DAP client to launch `jennings-handler dap` over stdio. Use a
`launch` request with these example arguments.

```json
{
  "program": "/path/to/demo.prg",
  "entry": "1000",
  "symbols": ["/path/to/demo.sym"],
  "stopOnEntry": true,
  "drives": ["8:1541"]
}
```

Only `program` is required. The debugger also accepts `stub`, `file`, `kind`,
`base`, `song` and `noDrive` with the same meanings as in `debug`. Use hex
strings for addresses. Send `configurationDone` after the initialized event.
The default is to stop on entry.

Thread 1 is the C64. Each attached drive has its unit number as the thread ID.
The stack lists the current instruction and recent active JSR callers whose
return addresses still match stack memory. C64 BRK frames name the triggering instruction.
For IRQ and NMI the frame uses the stacked return PC and status, with A, X
and Y from the first handler fetch. Hardware interrupt frames become
available after the handler starts executing. The native history retains up to
4096 instructions per CPU. Older or overwritten frames can be absent.
Caller registers show their values at the call. Memory reads always use live
memory. The current frame allows setVariable for PC, A, X, Y, SP and P using
lowercase names. writeMemory accepts base64 data and a memory reference.
Each successful edit starts a new reverse history. Use the frame ID with evaluate,
for example `cpu(@counter) + x`. Memory references carry the drive unit in
the upper bits and a 16-bit address. Use readMemory or disassemble with the
returned reference. Negative instruction offsets use contiguous execution
history and show `??` for unknown boundaries.

Set instruction breakpoints with instruction references, and data breakpoints
with a symbol or hex address passed to dataBreakpointInfo. Conditions accept
debugger expressions. Pause before changing breakpoints. Continue, pause,
stepIn, next, stepOut, stepBack and reverseContinue operate on the shared
machine. Reverse commands require session checkpoints. Terminate or disconnect
ends the adapter.

## Source breakpoints

Set `source` to an ACME file. Jennings assembles it at launch and checks
the emitted instructions against C64 memory. For an ld65 project use
`sourceMap` with a .dbg file that includes file, line, segment and span
records. Relative source paths resolve from the debug file directory.
For a relocated image, set `sourceOffset` to the signed byte displacement
from the assembled addresses. ACME validation checks those loaded addresses.
When the current instruction has changed, the frame name includes
`[modified]` and disassembly de-emphasizes the stale mapping. The line
still refers to the original source. ld65 tables supply locations only.

Step-in, step-over and reverse-step group consecutive instructions mapped
to the same line until a stop or a repeated address. Request
`granularity: "instruction"` to visit individual instructions.

The debugger reports mapped lines in frames and disassembly. Use
loadedSources and breakpointLocations to list sites. A source breakpoint
applies to every instruction mapped to that line, including macro expansions.
At shared addresses, any matching source or instruction condition stops the CPU.

## Persistent checkpoints

```sh
jennings-handler debug demo.prg --entry 1000 --do 'step 20; checkpoint stop.json'
jennings-handler debug demo.prg --entry 1000 --resume stop.json --do 'regs; back'
```

A DAP client can send the custom request `jennings/checkpoint` with a
`path` argument and provide that file in the next launch's `resume` field.
Use a new filename each time.

Use a `.jhs` filename for native restore. For example, use
`--do 'step 20; checkpoint stop.jhs'` and then `--resume stop.jhs`.
Launch with the same program, machine build, ROMs, devices and media.
Only open trusted checkpoints. The archive restores the current machine
without replaying from launch. It includes recent instructions, watches,
breakpoints and every retained reverse checkpoint. Large RAM expansions
and long reverse histories increase archive size. A client can replace
breakpoints after launch.

Other filenames select JSON replay. The JSON file records cycles, media controls,
debugger edits and state digests. Keep the original program and launch
options, including drive images and scripted inputs. Replay repeats execution
from launch and checks the state before and after edits and at the saved
stop. Divergence fails the launch. Reapply breakpoints in the client.
Checkpoints are unavailable after an external binary monitor session.

## VS Code on Linux

See the [extension host smoke test](vscode-test.md) for automated verification.

Install the Python package and start VS Code with `jennings-handler` on
its PATH. From a source checkout, link the local [debugger contribution](https://code.visualstudio.com/api/extension-guides/debugger-extension)
into the extension directory.

```sh
mkdir -p ~/.vscode/extensions
ln -s "$PWD/vscode" ~/.vscode/extensions/local.jennings-handler
```

Reload the editor, choose **Jennings C64** in **Run and Debug**, and edit
the program path in the generated launch configuration. Open the
Disassembly view after the first stop, or select the Jennings ACME language
mode for source breakpoints.
