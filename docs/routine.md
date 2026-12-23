# Observed routines

```sh
jennings-handler why game.prg routine:1200 --frames 100
jennings-handler why music.sid routine:1003 --song 1 --frames 64 --json
jennings-handler why saved/ routine:1200
```

Use a hexadecimal entry PC. A saved program run needs `--access-log`.
The JSON `routine` object summarizes the recorded executions at that PC.

* `calls` counts activations at trace or host entry, subroutine calls and
  interrupt entry. A branch back to the entry stays in the same activation.
  `returns` counts observed returns. A JSR with an observed continuation
  must resume at the instruction after the call to count as returned.
  `callers` and `callees` count JSR edges by call site.
* `instructions` and `cycles` profile direct execution. Elapsed time
  between successive fetches includes stalls. `untimed` counts fetches
  without a successor in the same capture segment. Host gaps are excluded.
* `loops` counts traversals of edges to a dominator in the observed
  control-flow graph. A call resumes at its continuation in this graph.
* `effects` counts direct, non-dummy CPU transfers by address, physical
  chip and direction. Stack traffic is included.
* `inputs` lists registers and flags read before their first definition
  in at least one invocation. `clobbers` lists writes, including values
  restored later. These use opcode semantics over the invocation including
  nested execution. Implicit call and return stack operations are excluded.

These summaries describe the captured path. Other inputs may follow
different paths. PC grouping can combine banks and code generations.
The call stack assumes conventional JSR/RTS and interrupt/RTI nesting.
A JMP into a shared tail remains part of its caller.

The JSON `variables` list separates RAM reads and writes by observed use.
Each address can appear in several roles, including direct, indexed,
pointer low or high and indirect target. Stack operations are omitted.
These roles identify how code accessed each byte. They cannot establish
a source-language type or an array length from partial execution.
