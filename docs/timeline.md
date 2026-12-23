# CPU transfer timeline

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
entry. Pixel comparison covers completed active lines. Audio samples,
drive instructions and unaccessed initial RAM are outside the comparison.

Use `--explain` for value definitions at differing CPU stores. A change in
timing can shift later records in every sequence. The comparison retains
both traces in memory. Start with a short interval. Exit status 0 indicates
equal observed sequences, 1 a difference and 2 an error.
