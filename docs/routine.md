# Observed routines and RAM variables

```sh
jennings-handler describe game.prg --frames 100
jennings-handler describe music.sid --song 1 --frames 64 --variables --json
jennings-handler describe saved/ --routine 1200 --mapping 07 --generation 2
jennings-handler why game.prg routine:1200 --semantics --frames 100
jennings-handler why saved/ variable:fb --json
```

A saved program run needs `--access-log`. Addresses and mappings are
hexadecimal. The JSON `origin` is `observed`. The results describe the
captured inputs and execution path.

## Entry identities and call graph

`describe` reports each entry PC, CPU mapping and generation separately.
Use `--routine` to restrict the entry PC, `--routines` for the routine list
and call graph, or `--variables` for RAM uses. The generation number starts
at 1 and advances when the bytes or mapping fetched at that entry change,
including a return to earlier code. These are [timeline](timeline.md)
generations. A patch elsewhere in the body can leave the entry unchanged.

`why routine:PC` combines observations at a PC and lists their entry
`variants`. The optional `--semantics` includes the same signature evidence
as the default query.

Each graph edge identifies the source and destination entries, site PC
and mapping, first cycle and count. `jsr` identifies a direct call.
`interrupt` covers BRK and hardware interrupt entry. A jump to another
observed JSR target in its recorded mapping is a candidate tail call.
An indirect JMP at an entry, in a subroutine or in an interrupt handler
can dispatch through a pointer. Such `tail` and `indirect` edges are marked
`inferred`. A computed jump might also select an internal code path.
Tail calls share the caller's return. A branch back to the entry stays
in the same activation.

* `calls` counts activations, including trace and host entries.
  `returns` counts observed returns. A JSR with a recorded continuation
  must resume after the call. The stack assumes conventional JSR/RTS
  and interrupt/RTI nesting. `depth` is the maximum number of active
  invocations of this entry PC and mapping, including recursion.
* `instructions` and `cycles` profile direct execution. Elapsed time
  between successive fetches includes stalls. `untimed` counts fetches
  without a successor in the same capture segment. Host gaps are excluded.
* `loops` counts traversals of edges to a dominator in the observed
  control-flow graph. A call resumes at its continuation in this graph.
* `effects` counts direct, non-dummy CPU transfers by address, physical
  chip and direction. Stack traffic is included.

## Register signature and memory evidence

`signature` gives a supporting PC and cycle plus the number of calls
exhibiting each register or flag use. Opcode semantics include nested
execution and omit implicit call and return stack operations.

* `inputs` are read before the first write in an invocation.
* `clobbers` are written, including values restored later.
* `outputs` are written during the invocation and consumed in the
  caller's first resumed instruction span before another write.
  The witness is the consumer. Later use beyond the span is unknown.

`variables` groups direct data RAM by address and observed use.
Each address can appear in several roles. Indexed witnesses include the
base operand, index register and effective offset. Pointer low and high
bytes are paired by instruction, with their base word and the resulting
target when a data transfer follows. Stack operations are omitted.
An increment or decrement records the opcode operation. The evidence
cannot establish source-language types, intent or full array lengths.

`why variable:ADDR` lists the sites, mappings, observed values and first
read and write witnesses across the run. Use the witness cycle with
`why origin:ADDR --cycle N` to follow a store to its inputs.

## Pattern and expression evidence

Each routine has a `patterns` list. A pattern records an observed mechanism.
Its presence alone cannot establish the program's purpose.

* `counter` records a RAM read and step by one, checked against the
  instruction's operation and the resulting byte modulo 256. `pointer`
  records the two physical address reads and the first base word.
* `array` records distinct observed offsets from the same indexed operand.
  The stride is the greatest common divisor of offset differences.
* `copy` requires a matching RAM or ROM load into the stored register for
  each RAM destination. The source and destination step together.
  `fill` requires the same immediate value at each destination.
  Both report contiguous runs within an uninterrupted span at a common
  load and store site. Register transforms and unrolled loops can prevent
  recognition. The destination is the first observed address in the run.
* `raster`, `sprite`, `vic` and `sid` identify reads and writes of named
  registers using the physical chip and decoded address.
* `loop` lists the natural loop body, observed exits and back-edge count.

`expressions` lists one-step register and comparison operations by PC.
The arguments are semantic inputs. `read[n]` names a zero-based data load
slot. Use `why origin:ADDR` to follow a particular result across instructions.

## Checking a corpus

Run `python tools/check_semantics.py manifest.json` with a JSON array
of independently labeled images. An example for a test SID follows.

```json
[
  {
    "path": "music.sid",
    "frames": 2,
    "song": 1,
    "expect": [{"kind": "sid", "address": 54272}],
    "reject": [{"kind": "raster"}]
  }
]
```

Paths are relative to the manifest. Optional `sha256` pins the input.
Set `entry` to a hexadecimal string for a PRG without a SYS line.
Pattern fields use exact JSON values and can include the routine `entry`
and `generation`. The tool checks byte-for-byte reassembly of the
initial recursive listing, replays the input and emits one JSON line per
case with missing or forbidden claims, elapsed times and throughput.
Any failed case gives a nonzero exit status.

For a missing corpus input, add `sources` (an array of HTTPS URLs) and its
lowercase `sha256` to the case. Pass `--fetch` to allow downloads. The
tool checks the digest and keeps fixtures under `build/semantic-cache` or
`--cache DIR`. Omit `--fetch` to replay offline. Use only trusted manifests.
