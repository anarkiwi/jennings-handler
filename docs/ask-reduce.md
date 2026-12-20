# Fact predicates and SID reduction

`jennings-handler ask IMAGE QUESTION` returns 0 for yes, 1 for no and 2 when the question cannot be answered. The answer includes the scope. Addresses are hexadecimal with optional `0x` or `$`. Quote shell metacharacters.

| Question | Condition |
| --- | --- |
| `refused[:TEXT]` | Play certification failed with an Unproven message containing TEXT. |
| `form:ROUTE` | An instruction uses this proof route. |
| `count:KEY>=N` | A certificate's numeric field reaches N. |
| `fact:executed:PC` | PC executed. |
| `fact:load:PC[:ADDR]`, `fact:store:PC[:ADDR]` | PC accesses the address, or any address if omitted. |
| `fact:handler:PC@observed` | The run entered an interrupt handler at PC. |
| `origin:QUERY=KIND` | The explanation from `why` ends in KIND. |
| `side:BRANCH-TARGET=OUTCOME` | The side has the given outcome. |
| `open[:CALLS]` | At least one song has no whole-state repeat within the call limit. |

For interrupt-driven SIDs, `@startup` restricts execution, load and store questions to the time before the first frame. See [interrupt analysis](analysis.md#interrupt-driven-sid-analysis).

Fact queries use certified song facts by default. Append `@song`, `@synthetic` or `@observed` to select the source. Use `@observed` with `--frames` and the run's input and drive options for a PRG. Select SID songs with repeated `--song N`. Set the certification horizon with `--songlengths FILE` or `--calls N` (one number or a comma-separated number per selected song in ascending order). `--cost` prints the count for the reducer. `--workers N` certifies the songs in up to N threads ([usage](usage.md#workers)).

`--stack CMD` runs the question with CMD as the Python command prefix. `--unlike CMD` requires a yes on the primary stack and a no on CMD. `ask --set FILE` reads a JSON array of objects containing `name`, `image` (relative to FILE) and `question`. Repeat `--stack LABEL=CMD` for multiple installations. The result lists each entry and stack as present, absent or unasked, with elapsed seconds.

## Reduce and replay

```sh
jennings-handler reduce original.sid small.sid --test 'jennings-handler ask {} fact:load:100D:1027'
jennings-handler reduce original.sid copy.sid --replay small.json
```

The reducer executes the test as a command with shell-style argument quoting. It replaces `{}` with the candidate path or appends it. Exit 0 keeps the problem. Use `--timeout S` to limit each test. `--metric` reads `reduce-cost: N` from stdout as the first cost component.

The other cost fields, in order, are the sum of play calls across distinct
initialized memories, the number of image bytes play reads, writes or executes,
the sum of the image bytes and the image length excluding the SID header and
embedded load address. A state still open after `--calls N` counts as N+1.
The test must pass and the full tuple must decrease for each accepted edit.

Init runs on the same C64 as proof queries. The reducer protects bytes used by
init as well as play from removal. Play uses a banked orbit when it accesses
the CPU port or a mapped window. `--max-cycles` (100000) bounds each play
call. `--mean-cycles` (19656) bounds the average play call. A jam, read from mapped
I/O in play or failure to return rejects the candidate.

For an open orbit that uses only flat RAM and I/O stores, the search can
combine several edits into one. It proposes edits using the PSID power-on
pattern outside initialized memory, preserving the CPU port and stack. A
proposal can reuse init when its edits miss init's footprint. Before writing
any edit to the manifest the reducer reruns init and play on the actual
machine configuration. The recorded pass names the last contributing pass.

The default `--passes one_song,inert,voices,sequences,counters,trim` repeats
until a round accepts no edits. Tables group song data by load site and
exclude code and bytes written by init or play.

| Pass | Edits |
|---|---|
| `one_song` | Reduce the song count or select a later song through a five-byte init stub. |
| `inert` | Zero unused image bytes. |
| `voices` | Copy one voice into another across tables with `--voices N` evenly spaced entries (default 3). |
| `sequences` | Move the last one or two bytes of contiguous table runs to earlier positions, first together and then by bisection. Also try clearing payloads bounded by zero or 255 in tables containing zero. |
| `counters` | Reduce reload values of cells decremented by DEC. Use an immediate load operand or the last song-data load before the store in that call. |
| `trim` | Remove unused trailing bytes. |
| `slice` | Opt in to replacing instructions with NOPs. Try JSRs first and split remaining groups down to a thirty-second. Without `--metric` an edit must decrease touched bytes. |

A nonzero `--seed` shuffles subset searches. The candidate lives under
`small.work/`. Interrupt the search to keep the best result. Replay verifies
the input digest, each edit and the output digest recorded in `small.json`.

### Comparing reducers

```sh
python tools/reduce_compare.py build/comparison /path/to/tunes/*.sid \
  --reference ../gravity-inversion/tools/reduce.py --python /path/to/reference/bin/python
```

This runs both reducers with `--test true --calls 2000`, checks each output
against its replay and reports wall time and cost per tune. A higher cost in
jennings-handler fails the comparison. Use a separate output directory per
corpus and keep the resulting SID files out of version control.
