# Fact predicates and SID reduction

`jennings-handler ask IMAGE QUESTION` returns 0 for yes, 1 for no and 2 when the question cannot be answered. The answer includes the scope. Addresses are hexadecimal with optional `0x` or `$`. Quote shell metacharacters.

| Question | Condition |
| --- | --- |
| `refused[:TEXT]` | Play certification failed with an Unproven message containing TEXT. |
| `form:ROUTE` | An instruction uses this proof route. |
| `count:KEY>=N` | A certificate's numeric field reaches N. |
| `fact:executed:PC` | PC executed. |
| `fact:load:PC[:ADDR]`, `fact:store:PC[:ADDR]` | PC accesses the address, or any address if omitted. |
| `origin:QUERY=KIND` | The explanation from `why` ends in KIND. |
| `side:BRANCH-TARGET=OUTCOME` | The side has the given outcome. |
| `open[:CALLS]` | At least one song has no whole-state repeat within the call limit. |

Fact queries use certified song facts by default. Append `@song`, `@synthetic` or `@observed` to select the source. Use `@observed` with `--frames` and the run's input and drive options for a PRG. Select SID songs with repeated `--song N`. Set the certification horizon with `--songlengths FILE` or `--calls N` (one number or a comma-separated number per selected song in ascending order). `--cost` prints the count for the reducer. `--workers N` certifies the songs in up to N threads ([usage](usage.md#workers)).

`--stack CMD` runs the question with CMD as the Python command prefix. `--unlike CMD` requires a yes on the primary stack and a no on CMD. `ask --set FILE` reads a JSON array of objects containing `name`, `image` (relative to FILE) and `question`. Repeat `--stack LABEL=CMD` for multiple installations. The result lists each entry and stack as present, absent or unasked, with elapsed seconds.

## Reduce and replay

```sh
jennings-handler reduce original.sid small.sid --test 'jennings-handler ask {} fact:load:100D:1027'
jennings-handler reduce original.sid copy.sid --replay small.json
```

The reducer executes the test as a command with shell-style argument quoting. It replaces `{}` with the candidate path or appends it. Exit 0 keeps the problem. Use `--timeout S` to limit each test. `--metric` reads `reduce-cost: N` from stdout as the first cost component. The remaining components are total play calls through repeat or `--calls`, touched image bytes, image byte sum and file size. Only a strictly smaller tuple qualifies. `--max-cycles` and `--mean-cycles` limit individual and average call costs. Init runs on the same booted C64 as proof queries and may read VIC-II and SID registers. Play cost uses a flat orbit with the initialized RAM and rejects jams, volatile reads and failed calls. Use a bank-aware `ask` predicate to verify any property that depends on port switching.

`--passes one_song,inert,voices,sequences,counters,trim` selects the default pass order. The passes bisect song count and try single-song init stubs, zero untouched data, simplify three-entry voice tables, simplify sequences terminated by zero or 255, clear read/write counters and remove trailing unused bytes. `--seed` controls table order. The test runs on a file in `small.work/`. Interrupt the search to keep the best result. Replay checks the original digest, edits and final digest recorded in `small.json`.
