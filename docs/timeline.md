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

Open the new file in a browser. The workspace runs offline and loads
all exported rows. Narrow large exports with the same address, device
or time filters used for JSON. Use `--kind all` to include instruction
fetches when following definitions. A cycle button shows the instruction,
raster position and matching CLI query. Replace `SAVED` with the capture
directory. PC labels apply to a CPU, mapping and PC across both panels.
Cycle notes apply to the selected event. **Save locally** persists both in
browser storage for this file path when available.

* Search for text, a label, a role or a chip. Indexed filters include
  `pc:1040`, `addr:d400` (hexadecimal) and `frame:126` (decimal). Select a PC,
  address page or routine endpoint to filter. The endpoint selects an
  entry PC, mapping and generation. **Go** jumps to a Run A cycle or the
  next available row, clearing filters.
* **Screen and sprites** shows the latest available Run A scanout when
  captured. Select a pixel to inspect physical bytes and the stores that
  supplied them. Sprite buttons isolate visible pixels by hardware sprite
  number, including reuse during the frame. Unobserved pixels are blank.
* **Pixel sources and value origins** includes the requested `--pixel`
  and `--origin` witnesses. Supply an exact Run A CPU store cycle for each
  origin. Select **Trace** and follow inputs or consumers through the
  definition graph. Links to writer and instruction cycles navigate the
  exported rows. Excluded cycles can leave gaps.
* **SID writes** plots byte values by register against exported time for
  each run. Select a register name to filter writes or click the plot to
  jump to the nearest write on that register. Dummy transfers are omitted.
* `--against` aligns events by C64 cycle relative to each capture's frame
  origin. A positive **Run B offset** pairs a later B cycle with A.
  **Align at rejoin** sets this offset from the first shared mapped fetch
  after a code divergence and seeks to its cycle. This uses the entire
  saved fetch history even when the export filters out fetch rows.
  Same-cycle ties follow export order. A dash marks a missing event.
  Scrolling and selection stay linked. Orange bars and **Differences only**
  identify gaps or differences in CPU, kind, PC, bytes, mapping, chip,
  address, direction, dummy state or value. Filters keep both sides if
  either matches. The memory map and call graph describe Run A.

### Chromium smoke test

On Linux with Chromium runtime libraries and the C64 ROM cache available,
run the optional browser test from the checkout in a virtual environment.

```sh
python -m pip install -e '.[browser]'
export PLAYWRIGHT_BROWSERS_PATH="$PWD/build/playwright"
python -m playwright install chromium --only-shell
python tools/check_timeline.py
```

The test assembles two programs and captures them in a temporary directory
under `build/`. It checks sprite selection, linked rows, search, saved
annotations, definition traversal, SID navigation and timing offsets.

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
A common suffix can still have different register values.
`fetch_alignment.rejoin` finds the first shared mapped instruction by
minimizing the larger skip, then total skips, then the left skip. It reports
the matching span, register agreement and next divergence. A repeated
loop body can match at different iterations. For transfers, RAM, VIC,
SID, interrupts, branches, drive execution and external RAM writes, `behavior` compares the ordered records
again without timestamps and flags timing-only differences. Pixel explanations
replay the selected frame to identify supplying writes. For paired store
definitions, `earliest_definition` shows the earliest differing instruction
or read on corresponding input paths, ordered by the first run. Divergent
graphs can have unmatched paths. This evidence does not establish a unique
cause. Transfer and pixel columns use temporary disk space proportional to
the run length. Comparison reads those columns in batches. Replay state and
individual explanations can grow with the program. Exit status 0 indicates
equal observed sequences, 1 a difference and 2 an error.
