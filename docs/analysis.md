# Examine a run

## Proof queries

```
jennings-handler why tune.sid 1023
jennings-handler why tune.sid end:1020
jennings-handler why tune.sid pc:100D --json
jennings-handler why tune.sid sides --frames 1
jennings-handler why tune.sid side:1016-1018
jennings-handler why tune.sid repeat --calls 1000
jennings-handler why tune.sid cell:FB@100D
jennings-handler dis tune.sid --run --synth
```

Addresses are hexadecimal. A byte query follows accesses and dispatch tables to their
sources. Use `end:` for the proof of an object's exclusive upper bound or `pc:` for
instruction execution, accesses and transfers. A program started from a SYS or entry
address gives observed facts and last writers. For a byte in a C64
`observed data` row, `why` also reports the row's inclusive address range.
The accesses cover the whole run. The range is from the end listing or,
for a snapshot saved with `--stages`, from each matching stage.

For SID play, `--song N` selects a song and can be repeated. `--frames N` controls
observation. `--songlengths FILE` sets documented lengths and `--calls N` bounds a proof
or repeat search. `--workers N` certifies the songs in up to N threads
([usage](usage.md#workers)). A repeat compares the whole retained memory state. Omit `@PC` from
a cell query to get its values across play.

A side is taken by a song, closed by a synthetic run, proven unreachable or open.
A side query on a side that is not taken adds deity-informant-evidence's explanation of it
(`synth.explain(got, branch, target)`, one `synthexplain.Explanation` from the search's
record in `Synthesized.evidence` and the side's operands): how its search ended where that
differs from the outcome, what decides it (`decided by the branch BEQ at $100F: Z=1 at
$100F`), the bytes it needs, each load its condition reads with its domain and kind and the
stores supplying it, and a closing run's stores at code no certified call runs and loads past
the song set's. `--json` gives the whole explanation as `proof`.
`--synth` adds the joined facts to the listing and labels sides, each with how synth's search
ended it where that differs from the outcome (`side $100C open (unread)`). A query prints its
chain, origin and scope. `--expect song|synthetic|observed|none` returns 1 for an unexpected
origin. An unanswered query returns 2.

### SID memory evidence

```sh
jennings-handler why tune.sid memory --song 1 --calls 100 --json
jennings-handler why tune.sid memory:1020-1027
jennings-handler why build/saved memory:d400
```

Use `memory` to find the instructions that read a table and the registers its
values can reach. The query requires a SID with a play entry. It uses certified
play calls, excludes synthetic paths and needs no observation frames.
A saved run retains its original song selection and proof scope.

- `sites` lists the exact addresses per instruction and direction. A filter
  selects one address or an inclusive range. Table bounds stay intact.
  `extent.end` is exclusive. `reach` can extend beyond it.
- `registers` gives the bus address, canonical address, register name and
  zero-based group index. A mirrored SID write keeps both addresses.
- `sinks` names possible consumers in the value-flow graph with a witness PC
  per tag. For indexed fields, `shared_index` relates RAM addresses to SID
  voices when the RAM access and register store share the same reaching
  index definitions and index values. This describes a static relationship.
  It does not pair individual reads with writes in time.
- `splits` pairs low and high byte tables. `pointers` gives pointer locations,
  base targets and the index bounds at indirect accesses.
- `scratch` lists bytes proven dead at play entry. A null value means the
  proof lacks that information. `patches` identifies written instruction
  bytes by PC and offset, with zero for an opcode. A write can repeat a value.

Banked proofs separate accesses by CPU port mapping and resolve registers only
when I/O is visible. They omit flat table, flow and instruction patch inferences.

Python consumers can reuse a C64 layout returned by `run.certified_layout`.
Its `context` carries the machine program and certificate for access reports.
The report contains plain JSON values and requires no C generation.

```python
from jennings_handler import load, memory, run

layout = run.certified_layout(load("tune.sid"), [(1, 100)])
report = memory.evidence(layout, range(0x1020, 0x1028))
```

### Access slots and SID voices

```sh
jennings-handler why tune.sid access:1042 --song 1 --calls 100 --json
jennings-handler why tune.sid voices --song 1 --calls 100
jennings-handler why build/saved voices --json
```

Both queries use the same play scope as `memory`. Use `access:PC` for one
instruction. Each site groups accesses by direction and CPU mapping. Within a
site, `slots` separates pointer fetches from data and keeps the base/index
pairs the proof supplies. A null slot means the proof only supports a combined
address set. Each slot lists its addresses, the half-open interval
`[start, end)` covering them and the missing runs as half-open `gaps`.
A load at offsets 0, 7 and 14 has a 15-byte interval and 12 gap bytes.
Another instruction may use those bytes.

Use `voices` to find stores to the same SID field on multiple voices.
A family records each original PC, bus address, canonical register and
zero-based voice. An indexed family uses one indexed store. A patched family
writes the operand of an absolute store. Copied stores need matching code
identified by the instruction graph from deity-informant-analysis. Three unrelated writes to
registers seven bytes apart are insufficient.

For flat play layouts, `sources` gives load sites that can reach a family,
and `routines` lists recognized subroutine entries, their callers and stores.
`loops` lists natural loops containing these stores or calls, with the header
and latch PCs. A back edge goes to a header that dominates the latch. This
identifies control flow without assuming a voice count or iteration order.
`exclusive` lists canonical registers whose play writers all belong to
families. Banked layouts only report indexed stores with a single visible
I/O mapping, opcode and base. They omit exclusivity, loop and routine claims.
A missing family means the evidence was insufficient for this scope.

To use the same store attribution in a generated-code census, call
`jennings_handler.voices.evidence(facts, image, layout=layout)` with certified
play facts and the post-init memory image. The optional layout reuses the
existing program graph. Join each store by PC and register, keeping init
replay and synthetic paths separate.

### Which instructions touch a range?

```sh
jennings-handler why game.prg range:0400-07e7
jennings-handler why game.prg range:2000-3fff --writes
jennings-handler why tune.sid range:d400-d414 --stride 7
jennings-handler why runs/a range:1020-10ff --reads --json
```

Both endpoints are inclusive hexadecimal addresses. A positive decimal
`--stride` selects every Nth byte starting at the lower endpoint. For
example, stride 7 above selects the frequency low bytes of all three SID
voices, `$D400`, `$D407` and `$D40E`. Use either `--reads` or `--writes`
to filter the default of both directions.

Each line groups one instruction's loads or stores. Coverage such as
`2/3` counts distinct selected addresses reached during the run. A printed
span uses the selected stride. Loads from a dispatch table also name the
entry, operand and dispatch site. No matching access gives exit status 2.

JSON reports the number of bytes `selected` and a list of `groups` ordered
by PC and direction. Each group gives `pc`, `store`, `addresses`, matching
`dispatch` rows, and addresses by evidence type in `origins`. A byte can
have multiple origins. The result's `origin` for `--expect` prioritises
certified song evidence, then synthetic, then observed. Synthetic stores
excluded from the proof join remain visible in `left_out`. Saved runs
answer the same queries from their retained facts without replay.

## CPU accesses and value provenance

```sh
jennings-handler why demo.prg access:4400 --frames 4
jennings-handler why demo.prg origin:d020 --frames 4 --json
jennings-handler dis demo.prg --run --frames 4 --save build/run --access-log
jennings-handler why build/run origin:d020
jennings-handler why tune.sid origin:d400 --song 1 --frames 8
```

For a program, `access:ADDR` lists CPU data transfers at a bus address in
cycle order. Each record gives the instruction PC and start cycle, physical
chip, mapping, byte, direction, dummy flag and absolute beam position.
Interrupt entry uses opcode 256. Instruction fetches, DMA and host edits
are outside this stream. For a SID, [`access:PC`](#access-slots-and-sid-voices)
retains its instruction-based meaning.

Display roles use VIC-II and CIA2 registers and sprite pointers immediately
before each transfer. A byte can have several roles. The roles describe
selected memory. Use [pixel evidence](usage.md#raster-evidence-in-program-listings)
to establish what the display fetched.

`origin:ADDR` explains the latest recorded write to that address, excluding
dummy CPU stores. A newer REU or host RAM write identifies the writer and
ends the trace there. CPU stores include active interrupt frames and the
last observed mapping change with candidate bank-control writes. CIA1
port reads can include scheduled keyboard and joystick state. These
events provide context. They cannot establish which input drove a pin. Check the reported chip when RAM and a device share an address.
The numbered definitions follow registers, flags, arithmetic, stack transfers
and RAM loads back to earlier stores. Each instruction uses the bytes fetched
during that execution. In JSON, `inputs[].definition` refers to another node
by ID. An `operand` records the fetched byte, address and physical storage.
A fetched RAM opcode with an observed matching writer adds an
`["opcode", 0]` input, including the writer that selected the operation.
For RAM operands, the most recent observed matching CPU store links to
its own definition graph. This includes patches to immediates and, with
`--addressed`, address operands. A later host or DMA edit ends that path,
even when the written value is unchanged. `writer` records the source
and cycle. Device boundaries can include a named hardware `register`.
A null link ends at an operand, a read without an established writer,
an incoming register or a transfer without enough evidence. Device reads,
intervening external writes and unavailable stack effects stop the relevant
path. Use `--addressed` to follow pointer and index inputs and `--control`
to include branch predicates up to joins inferred from the observed graph.
These dependencies describe the recorded execution. Use `--cycle N` for
one exact store cycle, or `--frame N` for the last store in a raster frame.
The [timeline](timeline.md) lists the available cycles and frames.

For a SID select one song. Hosted calls use frame 0 for init and number
play calls from 1. Register and branch evidence stops at host entries.
RAM definitions can reach back through previous play calls and init.
Interrupt-driven tunes use continuous execution through the last complete frame and verify
SID writes against a separate playback. Use `--frames` to bound observation.

Program snapshots retain this optional evidence with `--access-log`.
Keep `access.bin` with the snapshot. Live origin queries use memory proportional to execution
length. Start with a short run. Live program access queries retain only
transfers at the requested address.

## Control flow

```sh
jennings-handler why game.prg unreachable:2000 --frames 100
jennings-handler why game.prg indirect:1450 --frames 100 --json
jennings-handler why build/saved indirect:1450
```

Use a C64 RAM program or a program snapshot saved with the initial image.
Supply `--entry` for a raw program without a known start. Both queries
decode the initial image with branch pruning disabled. Execution evidence
covers the whole run, including later changes to code. Use
[`history:PC`](#instruction-history) to inspect those changes.

`unreachable:TARGET` examines each decoded conditional branch leading
to TARGET, including fallthrough. An observed side has a recorded edge.
An unreachable side has a flag proof under the decoded control flow,
including observed edges and writes. An unobserved side has neither.
Another path can execute TARGET even when a specific branch cannot take
that side. The separate `executed` field and `--expect observed` refer to
the address itself.

`indirect:PC` requires a decoded `JMP (addr)`. The query replays a bounded
chain of unique predecessors from unknown registers. It shows where each
pointer byte came from, including the 6510 page wrap at $xxFF. Replay
uses loaded image bytes outside I/O, excluding decoded direct and indexed
stores and observed writes. A single resulting word is a candidate under
those assumptions. Static descent targets and observed transfers are
listed separately. An unknown pointer can still have observed targets.
In [HTML listings](usage.md#linked-listings-and-graphs), follow the pointer
reference to inspect its storage when the listing covers that address.

## Instruction history

```sh
jennings-handler why demo.prg history:00d5 --frames 100
jennings-handler dis demo.prg --run --frames 100 --save build/demo
jennings-handler why build/demo history:00d5 --json
```

For a program, each generation begins when the instruction bytes or CPU mapping
at that PC differ from its previous execution. An operand edit, a bank switch
and a return to earlier code each start a generation. Writes that are overwritten
before execution do not. The cycle bounds and count cover executions at this PC.
`next` is the next observed PC after the first execution, which can be an
interrupt handler.

Each RAM byte can name its last value-changing writer before the first fetch
of that generation. ROM fetches exclude writes to underlying RAM. The readers
and overlapping instruction starts describe address reuse across the entire
run, including other mappings. Saved program runs include this evidence.
Recreate older snapshots to query instruction history.

## Interrupt-driven SID analysis

With the `sid` extra, a non-BASIC SID without a play address runs under
the same driver as `sidtrace`. The main interrupt determines the frame
boundary. Observation includes the driver, setup, foreground code and
all other interrupt sources. Each traced write must match the timing run
in cycle, register, value, instruction PC and last read address. A tune
without a detected play source can still be observed for video frames.
Its startup evidence ends at the first interrupt or the end of observation.

```sh
tune="$HVSC_ROOT/DEMOS/0-9/3_Oversample.sid"
lengths="$HVSC_ROOT/DOCUMENTS/Songlengths.md5"
jennings-handler dis "$tune" --run --songlengths "$lengths" --save build/sample
jennings-handler why build/sample pc:4f35 --expect observed
jennings-handler why build/sample d418
jennings-handler ask "$tune" fact:handler:4f35@observed --songlengths "$lengths"
```

The saved `interrupts.json` groups evidence by one-based song. It gives
the elapsed cycles from driver reset to the end of the observed prefix,
entry counts by source and destination, SID write counts by instruction,
register and active handler, and the observed accesses before the first
frame. A null source denotes foreground execution including driver setup.
`why` reports observed evidence. Certification, synthesis and recurrence
queries require a play entry.

For [Soundmonitor](https://github.com/anarkiwi/gravity-inversion/issues/46)
the raster handler at `$4F35` acknowledges the VIC and jumps to `$C01F`.
The foreground loop reads samples through `($BA),Y` and writes the high
and low nibbles to `$D418` at `$5166` and `$5170`. A C lift needs both
execution paths, shared RAM and the interrupt return context. Treating
the handler as an ordinary play subroutine would omit the sample stream.
Use `sidtrace --detail` to check the interleaving against the lift.

### The player of an interrupt-driven tune

`jennings_handler.player.find(image, song)` finds the routine a SID without a play address
plays from, as code to call once per interrupt. It takes the call tree of the machine's
interrupts and picks the outermost subroutine that makes every SID write (`subroutine`), else
the handler the tune installed, behind a caller that enters it as the CPU does (`handler`).
Then it calls that routine alone from the RAM of its first call. Each device load gets the
value the machine read there, whether a timer, the raster or the SID's own oscillator. The
routine is returned only if its SID writes are the machine's in every compared call.

The calls compared start after the last SID write code outside interrupts makes, or where
that does not match, once the tune has settled. `registers` and `sid` hold the CPU's and the
SID's registers at the first of them, `writes` the SID writes of each and `period` the mean
cycles between them.

The other `kind`s name why the interrupt alone is not the player: `foreground` (code outside
interrupts writes the SID during the calls, as Soundmonitor's sample loop does), `sources` (an
IRQ and an NMI both write it), `jammed`, `silent` (the calls write nothing), or `differs`, whose
`first` is the first call that differs, as where one interrupt arrives inside another.

`find` compares the routine as the machine runs and tries the next candidate at the first call
that differs. `kind` is what was known there: a tune whose code outside interrupts first writes
the SID later is `differs`, not `foreground`, and only one compared to the end is `silent`.
`calls` counts the calls reached. A call is judged once it has every load it asks for, whether or
not its interrupt has returned: one interrupted for good holds up the rest only while it lacks
a load. The machine is run for at most `PATIENCE` times the mean time between the calls so far,
or a video frame where that is less, for each call asked for. The first call of the
routine tried is waited for at the pace its calls had when the machine was first watched.
Finding a song again, as for another `count`, starts from the same first watch: that of the last
`OPENINGS` songs is kept, by the file's bytes, the song and the SIDs' addresses and models.

### Local library tests

`tests/test_player.py` checks each kind against the local library pinned in `fixtures.toml`.
Before merging, require both the GitHub test suite and the offline corpus check below.
Set `FIXTURECACHE_SOURCES` to an existing HVSC directory and `C64_ROMS` to
the directory with the verified C64 ROMs and power-on data.
The offline check verifies each input hash and fails on missing fixtures.

```sh
tools/check_hvsc.sh
```

The CI container runs the remaining tests with required program fixtures and the same
coverage threshold. Its test stage uses an offline fixture cache.

## Snapshots

```
jennings-handler dis a.sid --run --save runs/a
jennings-handler info b.sid --run --save runs/b
jennings-handler why runs/a 1023
jennings-handler diff runs/a runs/b --json
```

Use `--save DIR` with `dis`, `info` or `xref`. The directory includes a stamp, state
digests, observed and certified facts, side outcomes, memory layout, cell classifications,
byte explanations and a full listing. The pickles keep synth's evidence and its side
explanations, so `why` on a saved run explains a side as the run did. For programs without a SID play routine the
proof-specific records are empty. Keep the pickle files for `why` on the same installation.
Use only trusted snapshots. Regenerate saved Python objects after migrating providers. The portable comparison uses JSON and the listing even
when pickle files are missing. Exit status is 0 for equal stages, 1 for a difference
and 2 for invalid input. The input hash and installation versions describe the run
and do not count as stage differences.

### Comparing existing analyses in Python

`jennings_handler.triage` also accepts results produced by another caller of
deity-informant-evidence and deity-informant-memory. Save the resulting dictionaries as JSON to compare
analyses without replaying the tune.

```python
from jennings_handler import triage

report = triage.summary(song, synthetic, scope=scope, dispatch=dispatch)
model = triage.memory(layout, addresses, progress=True)
evidence = triage.Evidence(report)
for kind, key in evidence.accesses(0xD400):
    print(evidence.record(kind, key))
for group in evidence.access_range(0xD400, 0xD415, step=7):
    print(group["pc"], group["store"], group["addresses"])
    for key in group["keys"]:
        print(evidence.record(*key))
```

`access_range(start, stop, step=1)` queries a half-open range with positive
stride. It returns groups ordered by PC and store flag, with ascending
addresses and corresponding access keys. Each group includes `dispatch`
rows from `tables(addr)` for matching load PCs, with the address in `addr`.
The keys include synthetic stores omitted from the join.

`song` is certified Facts. The synthetic result, JSON scope and dispatch
tables are optional. Pass a deity-informant-evidence `Sources` instance as the second
argument to `Evidence` for individual run contributors. Compare two reports
with `elements_diff(old["song"], new["song"])` and `synth_diff(old, new)`.
Use `memory_diff` on two models to locate changes to objects, overruns,
byte classifications and mirrors.

## SID register writes

```
jennings-handler sidtrace tune.sid --song 1 --songlengths Songlengths.md5 --detail
jennings-handler sidtrace tune.sid --song 1 --capture tune.1.csv.zst
jennings-handler sidtrace tune.sid edit.sid --songlengths Songlengths.md5 --times 2
jennings-handler sidtrace tune.sid player.prg --frame-pc 0815 --frames 100
```

With the `sid` extra, RSIDs and zero-play PSIDs run under the sidplayfp driver.
The interrupt source responsible for the most distinct registers sets the frame
boundary at handler entry. Use `--frame-pc` to select an explicit boundary.
The initial group includes driver setup. For these tunes `--detail` also appends
the active source and vector destination (null and -1 outside a handler).
BASIC RSIDs use the program path and cannot be checked against a capture.

Each play call or PRG frame starts a new group. PRGs use VIC interrupt entries by
default. A cartridge runs from its reset and a tape from `READY` (as `--run` runs them), the
first group from there. Supply a PC reached once a frame to select a different boundary. The input
and drive options match `--run`. A comparison checks register and value in order,
including initialization, and returns 1 at a difference. Frame and write numbers start
at one, with frame zero reserved for initialization. `--times K` multiplies the length.

`--json` gives lists of writes for one song or a mapping by song for several songs.
Each write contains cycles from the boundary, register offset from $D400 and value.
`--detail` appends the instruction PC and the address of the most recent CPU data load.
The address persists across calls. Instruction fetches and stack traffic leave it
unchanged. An unavailable field is -1 in JSON. The last load is a clue to a table
lookup, even when intervening instructions modify the value. An initialization group appears first if it
contains writes. The Python API `run.sid_writes(img, frames, song=1)` returns play
frames by default. Use `include_init=True` to always include the initialization group.


### Checking a player

With the `sid` extra, `--capture` compares one PSID or RSID song (defaulting to the start
song) against a plain or zstd-compressed sidtrace CSV. It checks the first SID's
register state for every complete call in the capture, allowing the renderer's
silent lead-in. The first difference reports the zero-based capture frame,
register and both values. Exit status is 0 for a match, 1 for a difference
and 2 for invalid input.

For a differential check, run the following from the checkout with local tunes.

```
python tools/check_sidtrace.py --songlengths C64Music/DOCUMENTS/Songlengths.md5 *.sid
```

The check covers init and every listed subtune through its documented duration.
An unlisted tune requires an explicit `--frames` play-call count. For an assembled
player use its measured loop length. The check compares each write's register,
value, PC and last read in order on the first SID's writable registers. The
reference runs flat and the paced machine accounts for bus stalls, so their
cycle offsets can differ.

Python consumers can use `jennings_handler.psid.trace_psid` for the flat
reference with watches, remapping and zero-based subtune indices. Its detail
records are (register, last read, PC, value, cycle). Use
`jennings_handler.playcoverage.coverage` for byte hits and branch edges over
play calls, with `init=True` to include init. Pass the resulting map to
`playcoverage.one_way` or `playcoverage.code_bytes`.

### Timed SID register logs

With the `sid` extra, export one song to a new file or compare it with a
pysidtracker register log. Each row gives the absolute machine cycle, the
register offset from `$D400` and the byte, all in decimal. This includes init
and repeated writes. Logs support offsets 0 through 24 on the first SID.
The native SID timestamps the write at the next PHI1. When comparing with
a PHI2 bus trace, a write at bus cycle N appears at SID clock N + 1.

```sh
jennings-handler sidtrace tune.sid --song 1 --frames 100 --export-reglog tune.log
jennings-handler sidtrace edit.sid --song 1 --frames 100 --compare-reglog tune.log
```

Comparison requires the same clock origin. It reports the first difference
including timing or a missing write and exits 1. The ordinary two-image
comparison still compares register and value within each frame.

### Checking a native translation

`run.interrupt_fetches(image, calls={song: number})`, or `seconds=`, gives what a translation is
made of: the opcodes run at each PC over all the songs (`fetches`), and each song's `cycles` and
`calls`. It runs each song once and keeps nothing else, `workers` songs at a time on threads;
the results are `run.interrupt_analysis`'s. A song given seconds ends when
they are over, and its `calls` are those that began in them: a tune's own interrupts may come at
another pace than its timers suggest, or change it.

`run.interrupt_analysis(image, counts)` returns per-song evidence under
`interrupts[song]`, including `cycles`. For a run without external inputs,
pass that count and a trusted shared library implementing the vagrant-moses
`moses_step_v1` ABI to
`jennings_handler.interrupt.verify_translation(image, song, cycles, library)`.
Both machines start at the same driver reset. Each checkpoint compares all
SID writes with their cycles, instruction PCs and last read addresses,
the sequence of interrupt events and the canonical machine state.
The result is the number of matching writes. A mismatch raises an error.
