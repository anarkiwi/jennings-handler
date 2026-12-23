# Execution timeline

```sh
jennings-handler dis game.prg --run --frames 150 --access-log --save saved
jennings-handler timeline saved --address d020 --last
jennings-handler timeline saved --pc 1040 --generation 2 --writes
jennings-handler timeline saved --frames 100:120 --changed 4000:5fff --json
jennings-handler timeline saved --cycles 10:500 --device ram --mapping 7 --reads --nth 3
```

Addresses, PC and mapping are hexadecimal. Frame and cycle numbers are decimal.
Ranges include both ends. Filters intersect. The first occurrence and first
instruction generation are numbered one. A generation advances at a PC when
the mapped instruction bytes or mapping change. Missing instruction evidence
leaves the generation empty. Reads and writes include dummy CPU transfers.
`--changed` selects CPU RAM writes that changed a byte according to the
machine's write log. It requires a capture with change evidence.

JSON is a chronological array. Append a store's `origin` argument list to
`jennings-handler why saved` to inspect that exact write. The first query
loads snapshot metadata, maps `access.bin` read-only and builds `timeline.sqlite` beside it.
Subsequent queries stream indexed rows. The index rebuilds when the size or
modification time of `run.pkl` or `access.bin` changes. Delete it to force a rebuild.

The default `--kind bus` includes CPU transfers and interrupt transfers.
Select `--kind fetch` for instructions, `--kind interrupt` for interrupt
transfers, `--kind dma` for REU RAM writes, `--kind external` for other
non-CPU RAM writes, or `--kind all` for all recorded events. The shared
`cycle` is the containing C64 cycle. Equal cycles preserve separate events
without claiming subcycle order. Use `--unit 0` for C64 and `--unit 8` for
drive 8. Drive fetches include the drive clock in `local` and require a new
capture with a drive attached. The event address for a fetch is its PC.

## Offline workspace

```sh
jennings-handler timeline saved --kind all --frames 125:130 --against edited --pixel 4,8 --origin 2476037 --html runs.html
```

Use a CPU store cycle from your own run for `--origin`. Repeat it or
`--pixel` to include more evidence. Pixel sources use the latest observed
active window. Select a memory page, call endpoint, PC or writer cycle to
filter the exported rows. The SID filter selects sound chip transfers.
The memory map, call edges, pixels and definitions describe the first run.
The second run shares filters and page number. Rows are ordered independently.
Cycle notes stay in the browser's local storage when available.

For an offline view, run `jennings-handler timeline saved --writes --html writes.html`.
Open the new file, search by PC, role or device and select a cycle to see
the raster position and matching query. Replace `SAVED` in that query with
your snapshot directory. The browser loads all selected rows. Narrow large
exports with the same address, device or time filters used for JSON.

## Compare executions

```sh
jennings-handler compare original.prg modified.prg --frames 100 --explain --json
```

Each replay uses the same load, drive and input options. The result gives
the first difference in each ordered sequence of instruction fetches,
register states, branch successors, CPU transfers, RAM writes, VIC and SID
writes, interrupt transfers and active display pixels. A missing record is
null. Instruction comparison uses the opcode length at each mapped fetch.
Branch successors are the next observed fetch, which can be an interrupt
entry. Pixel comparison covers completed active lines. Audio samples
and unaccessed initial RAM are outside the comparison. Attached drives
are compared separately by instruction, registers and both clocks.

Use `--explain` for value definitions at differing CPU stores. A change in
timing can shift later records in every sequence. The fetch alignment reports timing-only
differences and the start of an exact common suffix when ignoring timestamps.
A common suffix can still have different register values. Pixel explanations
replay the selected frame to identify supplying writes. For paired store
definitions, `earliest_definition` shows the earliest differing instruction
or read on corresponding input paths, ordered by the first run. Divergent
graphs can have unmatched paths. This evidence does not establish a unique
cause. Transfer and pixel columns use temporary disk space proportional to
the run length. Comparison reads those columns in batches. Replay state and
individual explanations can grow with the program. Exit status 0 indicates
equal observed sequences, 1 a difference and 2 an error.
