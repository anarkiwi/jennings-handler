# Design

jennings-handler is a consumer in the stack (deity-informant docs/stack.md). It has no analysis
of its own. Each capability it presents belongs to a library:

| Step | Library call |
|---|---|
| Open containers | vagrant-moses `media.iter_prgs` |
| Read a `.sid` | pypsid `SidFile.parse` |
| The `$01` a PSID entry runs under | vagrant-moses `c64.psid_iomap` |
| PRG, snapshot, dump, raw | dejennings `load`, `load_bytes`, `Image` |
| Free-running observed facts | awhbitahl `freerun.run`, `resume`, `play` on vagrant-moses' machine and ROMs |
| Start states, certified facts | awhbitahl `provenance.starts`, `facts.certify` |
| Memory objects, presentation extents | darc-cyty `extents.layout(...).extents()` (device names from vagrant-moses `regnames.lookup`) |
| BASIC RSID | pypsid `SidHeader.is_basic` |
| Coverage listings and sites | `jennings_handler.listing` (dejennings `descend`, `text`), awhbitahl's coverage sidecars and `segments.cut` |
| Commands, descent, listing, source, round trip | dejennings `cli.main(loader=..., front=...)` |

The app's `Front` is a dejennings `cli.FrontEnd`: it adds the app's options to dejennings'
parser and help, loads with the app's loader, and with `--run` gives dejennings the oracle of
the run's facts and darc-cyty's extents, after `--entry` and `--overlay` apply.

## Library hooks wanted

| Library | Hook | Why |
|---|---|---|
| pysidtracker | a player's `JMP` slot table at the load address as entries | dejennings 0.1.1 moved them to SID-specific tooling; the app doesn't take them |
