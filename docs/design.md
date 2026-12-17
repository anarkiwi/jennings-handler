# Design

jennings-handler is a consumer in the stack (deity-informant docs/stack.md). It has no analysis
of its own. Each capability it presents belongs to a library:

| Step | Library call |
|---|---|
| Open containers | vagrant-moses `media.iter_prgs` |
| Read a `.sid` | pypsid `SidFile.parse` |
| The `$01` a PSID entry runs under | vagrant-moses `c64.psid_iomap` |
| PRG, snapshot, dump, raw | dejennings `load`, `load_bytes`, `Image` |
| Observed facts | awhbitahl `trace.collect` |
| Start states, certified facts | awhbitahl `provenance.starts`, `facts.certify` |
| Memory objects | darc-cyty `extents.layout` (device names from vagrant-moses `regnames.lookup`) |
| Frame length | vagrant-moses `memmap.PAL`/`NTSC` |
| Commands, descent, listing, source, round trip | dejennings `cli.main(loader=...)` |

The loader passed to `cli.main` returns the `Image`. Extents travel in `Image.extents`, which
dejennings' descent and sweep read. The oracle travels through `--facts`: with `--run`, the
loader writes the facts JSON to a temporary file that the app names on dejennings' command line.

## Library hooks wanted

These are changes to make in the libraries. The app does not work around them.

| Library | Hook | Why |
|---|---|---|
| dejennings | `cli.main(..., oracle=, extents=)` or a context hook returning `(Image, Oracle, extents)` | `--run` hands the oracle over through a temporary `--facts` file |
| dejennings | a way for a front end to add its own options to the parser and help | the app parses its options with `parse_known_args` and prints its help before dejennings' |
| dejennings | entries given with `--entry` visible to the loader | `--run` on raw bytes or a dump has no entry to run from |
| awhbitahl | observed facts from a free-running vagrant-moses machine: N frames from an entry with interrupts (IRQ/NMI entries, banks per start) | `trace` is call-driven (`run_to_rts`) on a flat 64 KiB core without I/O; PRG and snapshot runs are one call |
| awhbitahl | `trace.Facts` as the dejennings `Oracle`, including `fetches` (opcode values per start) and per-site `accesses` with the store bit, as `coverage.listing.oracle` does for coverage maps | the app gives executed starts and transfers only |
| awhbitahl | init and play under the PSID driver's banking and ROMs | tunes that call KERNAL or BASIC run on flat RAM |
| darc-cyty | a layout from facts alone that computes the code's index ranges itself (`ranges.Code` over `Program.graph`) | the app passes no code ranges, so no extent ends at a `range` |
| darc-cyty | its objects as presentation extents (start, end, stride, name, words, split) | the app maps each object to a bytes extent whose stride is its tables' shared stride, else 1 |
| pypsid | `SidHeader.is_basic` (RSID flag bit 1) | the app recognises a BASIC RSID by load `$0801` and init 0 |
| pypsid or dejennings | a player's `JMP` slot table at the load address as entries | dejennings 0.1.1 took these and the app doesn't |
