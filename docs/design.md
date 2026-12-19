# Design

jennings-handler is a consumer in the stack (deity-informant docs/stack.md). It has no analysis
of its own. Each capability it presents belongs to a library:

| Step | Library call |
|---|---|
| Open containers | vagrant-moses `media.iter_prgs` |
| Read a `.sid` | pypsid `SidFile.parse` |
| The `$01` a PSID entry runs under | vagrant-moses `c64.psid_iomap` |
| A player's `JMP` slot table at the load address as `slot` entries (optional, `[sid]` extra) | pysidtracker `slots.add_slots` |
| PRG, snapshot, dump, raw | dejennings `load`, `load_bytes`, `Image` |
| Free-running observed facts | awhbitahl `freerun.run`, `resume`, `play` on vagrant-moses' machine and ROMs |
| Interrupt entries named `irq`/`nmi`, their beams | awhbitahl `Facts.entries` (from the run's entry events) as dejennings `Image.entry`; `Facts.entry_beams` on stderr |
| A snapshot's chip state on resume | awhbitahl `freerun.resume`, `states`, `stages`, `who_writes` with `chips=` (the snapshot's bytes, checked by vagrant-moses `vsf.chips`); `debug`: vagrant-moses `vsf.machine` |
| Value search at cuts (`where`) | awhbitahl `freerun.cut`, `freerun.states(at=...)`, `freerun.where` |
| Who wrote a range up to a cut (`who-writes`) | awhbitahl `freerun.who_writes` (`WhoWrites`: `last`, `log`, `dropped`) |
| The run's end state, a jammed CPU | awhbitahl `freerun.states` (`Cut("end")`, `RunState`: registers, `$00`/`$01`, RAM, `jammed`, beam) |
| The end state's facts, each address by its last generation | dejennings `end_facts` over awhbitahl `freerun.stages` |
| Stages and their listings (`--stages`) | awhbitahl `freerun.stages` (`Stage`: cut `pc`, `cycle`, `end`, `facts`, `state`) into dejennings `cli.FrontEnd.stages`, read by `sections.Stage.of` and listed by `sections.listings(stages=...)` |
| Start states, certified facts | awhbitahl `provenance.starts`; `facts.certify(..., values=True, calls=[N or None per state])`, one call over every song (awhbitahl 0.8.0's planned pipeline) |
| Memory objects, presentation extents | darc-cyty `extents.layout(...).extents()` (device names from vagrant-moses `regnames.lookup`) |
| BASIC RSID | pypsid `SidHeader.is_basic` |
| Coverage listings and sites | `jennings_handler.listing` (dejennings `descend`, `text`), awhbitahl's coverage sidecars and `runfacts.certify(..., calls=N).accesses` (length mode) |
| Commands, descent, listing, source, round trip | dejennings `cli.main(loader=..., front=...)` |
| Debug session: boot, place, enter | vagrant-moses `kernal.boot`, `kernal.load_prg`, `Machine.reset`, `roms.rom_less` (`--stub`) |
| Step into, over, out, run to | vagrant-moses `Machine.run(limit, boundary=True)`, `drop_hits`, native `breakpoint` on the return or target pc |
| Breakpoints | vagrant-moses `Machine.breakpoint`, `clear_breakpoint`, `last_stop` (`"break"`); conditions in the app |
| Read and write watchpoints | vagrant-moses `Machine.watchpoint(..., dummy=)`, `clear_watchpoint`, `last_stop` (`targets`, `write`, `chip`), `pending_hits`, `pending_break`; conditions in the app |
| Who wrote this | vagrant-moses SMC `Recorder.watch`, `writes` (each row's `target`, `smc.TARGETS`), `writer` on a clone of the start (`Checkpoints.first()`) |
| Reverse step, seek (drives attached too) | jennings `replay.Checkpoints` (`step_back`, `seek`, `Nondeterministic`, `run=`, `pin_first`, `first()`, `start`) over vagrant-moses `Machine.clone()`, `digest()`, `run(limit, boundary=True)` |
| Registers, beam, banked memory | vagrant-moses `mpu`, `beam`, `memmap.region`, `Program.ldio`, the ROMs by base |
| Profile | vagrant-moses `set_decode_hook`, `beam`; routine names from `roms.KERNAL_ROUTINES`, `BASIC_ROUTINES` |
| Disassembly in the session | dejennings `insn_text` |

The app's `Front` is a dejennings `cli.FrontEnd`: it adds the app's options to dejennings'
parser and help, loads with the app's loader, and with `--run` gives dejennings the oracle of
the run's facts and darc-cyty's extents, after `--entry` and `--overlay` apply. For a program
that is not a `.sid` the oracle is dejennings' `end_facts` of the run's stages, and it also
takes the run's end state as the image's memory and reports it on
stderr; with `--stages` it gives dejennings the run's stages instead of the oracle. The run's
interrupt entries become entries of the image, named by their kind, and their beams go to
stderr. `where` and `who-writes` are the app's own commands, dispatched before dejennings'
parser as `debug` is: dejennings' `FrontEnd` adds options to its commands but no commands.

## Library hooks wanted

| Library | Hook | Why |
|---|---|---|
| vagrant-moses | a native call-stack profile: cycles per `JSR` target or interrupt entry and per raster line | `profile` attributes cycles in a Python decode hook |
| dejennings | `Oracle.entries` with each entry's kind (`{pc: "irq" or "nmi"}`), kept by `sections.Stage.of` | a stage's interrupt entries are listed `dynamic`: the app names the run's entries through the image, which only the end-state listing uses (P5) |
| awhbitahl | an input schedule on `freerun.run`, `resume`, `states`, `stages` and `who_writes` (vagrant-moses `Machine.schedule_inputs` events, kept across the clones and forks a run makes) | `--keys` and `--joy` scripts (P12) |
| awhbitahl | the beam of each I/O access in `freerun`'s facts (`{(pc, store): [[addr, line, line cycle], ...]}` or per register) | the raster position of I/O accesses (P16) |
| dejennings | a front-end hook for per-row comments in a listing (or entries' notes in `info`) | entry beams on the handler's row instead of stderr (P16) |
