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
| Debug session: boot, place, enter | vagrant-moses `kernal.boot`, `kernal.load_prg`, `Machine.reset`, `roms.rom_less` (`--stub`) |
| Step into, over, out, run to, breakpoints | vagrant-moses driver programs `Program.step`, `run_to`, budgets, `Machine.run_program` |
| Write watchpoints, who wrote this | vagrant-moses SMC `Recorder.watch`, `writes`, `writer` on a clone |
| Reverse step, seek | jennings `replay.Checkpoints` (`step_back`, `seek`, `Nondeterministic`) over vagrant-moses `Machine.clone()`, `digest()` |
| Registers, beam, banked memory | vagrant-moses `mpu`, `beam`, `memmap.region`, `Program.ldio`, the ROMs by base |
| Profile | vagrant-moses `set_decode_hook`, `beam`; routine names from `roms.KERNAL_ROUTINES`, `BASIC_ROUTINES` |
| Disassembly in the session | dejennings `insn_text` |

The app's `Front` is a dejennings `cli.FrontEnd`: it adds the app's options to dejennings'
parser and help, loads with the app's loader, and with `--run` gives dejennings the oracle of
the run's facts and darc-cyty's extents, after `--entry` and `--overlay` apply.

## Library hooks wanted

| Library | Hook | Why |
|---|---|---|
| pysidtracker | a player's `JMP` slot table at the load address as entries | dejennings 0.1.1 moved them to SID-specific tooling; the app doesn't take them |
| vagrant-moses | read watchpoints on `Machine` (stop after an instruction reading an address, with a value condition) | jennings' `Breakpoints` take a jennings MPU, not the machine; `debug` has execute and write stops only |
| vagrant-moses | `clone()` with drives attached | `Machine.clone()` refuses a machine with drives, so a session on one has no reverse execution, watchpoints or `who` |
| vagrant-moses | `run(limit)` to the first instruction boundary at or after `limit` without drives too (it stops at `limit`, mid-instruction) | the app wraps `Machine` to give jennings `Checkpoints` that run |
| vagrant-moses | an SMC `Recorder` armed at a parked decode attributes that instruction's writes to the next one; a watch row for an I/O store carries the RAM byte under the register, not the value stored | the session arms its shadow recorder on a moved start, and `who` on I/O shows the store's pc and cycle only |
| vagrant-moses | a native call-stack profile: cycles per `JSR` target or interrupt entry and per raster line | `profile` attributes cycles in a Python decode hook |
