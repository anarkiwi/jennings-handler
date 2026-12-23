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
The current instruction is the single stack frame on each CPU. Its registers
are available through scopes and variables. Use the frame ID with evaluate,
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

## VS Code on Linux

Install the Python package and start VS Code with `jennings-handler` on
its PATH. From a source checkout, link the local [debugger contribution](https://code.visualstudio.com/api/extension-guides/debugger-extension)
into the extension directory.

```sh
mkdir -p ~/.vscode/extensions
ln -s "$PWD/vscode" ~/.vscode/extensions/local.jennings-handler
```

Reload the editor, choose **Jennings C64** in **Run and Debug**, and edit
the program path in the generated launch configuration. Open the
Disassembly view after the first stop. Use instruction breakpoints there.
