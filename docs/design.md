# Design

jennings-handler is a consumer in the stack (deity-informant docs/stack.md). It has no analysis
of its own. Each capability it presents belongs to a library:

| Step | Library call |
|---|---|
| Open containers | vagrant-moses `media.iter_prgs(..., disks=False, tapes=...)`: a CRT whole, a TAP's KERNAL files (`debug`, `serve` and every run, `load.load_run`: the TAP whole, a KERNAL file only by `--file`); `images.disks.sniff` names a disk image's kind |
| KryoFlux stream sets (a directory, a stream file's set, a zip's) | vagrant-moses `images.kryoflux.stream_name`, `stream_sets` group the stream files into the set's `{name: bytes}` |
| A disk image's files and disk, for its drive | vagrant-moses `images.disks.load` (`Disk`, `MfmDisk` for a D81 or IMD; a KryoFlux set's `{name: bytes}`), decoded once: `media.iter_prgs` of that `Disk` lists its files, and a file keeps it as `Image.disk`, with its model from `images.disks.DRIVE_MODELS` |
| Track map (`tracks`) | vagrant-moses `images.image.loads` (`from_kryoflux` over `images.disks.parse` for a stream set) into a `DiskImage`, or an `images.mfmcap.MfmDisk` for a D81 or IMD; `images.diskmap.disk_map` (`DiskMap.tracks` survey rows, a 1581's per cylinder and head; `regions` with `Kind`, `KIND_CLASS`, `Stability`), `image.track_name`, `gcr.sectors_per_track`, `sector.SectorError.dos_code` |
| Read a `.sid` | pypsid `SidFile.parse` |
| The `$01` a PSID entry runs under | vagrant-moses `c64.psid_iomap` |
| A player's `JMP` slot table at the load address as `slot` entries (optional, `[sid]` extra) | pysidtracker `slots.add_slots` |
| PRG, snapshot, dump, raw | dejennings `load`, `load_bytes`, `Image` |
| Free-running observed facts | awhbitahl `freerun.run`, `resume`, `play` (a `.sid`'s songs in one call, `frames={song: N}` with `--songlengths`) on vagrant-moses' machine and ROMs |
| Interrupt entries named `irq`/`nmi`, their beams | awhbitahl `Facts.entries` (from the run's entry events) as dejennings `Oracle.entry_kinds` (`sections.Stage.of` and `end_facts` for a program, `listing.facts_oracle` for a `.sid`) and `Image.entry` (for `--linear`); `Facts.entry_beams` as `cli.FrontEnd.notes` on the handler's row and `info` entry line |
| The beam of each I/O access | awhbitahl `Facts.io_beams` as `cli.FrontEnd.notes` on the accessing instruction's row |
| Keys, joysticks, RESTORE and the freeze button (`--keys`, `--joy`, `--restore`, `--freeze`) | vagrant-moses `inputs.petscii`, `key_events`, `normalise`, the `JOY_*` bits; awhbitahl `freerun.frame_cycles` and `inputs=` on `run`, `resume`, `play`, `states`, `stages`, `who_writes` (a `(frame, "freeze")` counted in frames, every other event in cycles: `inputs.scheduled`); `debug`: vagrant-moses `Machine.schedule_inputs` |
| Drives on the serial bus (`--drive`, `--no-drive`, a disk image's own drive 8) | awhbitahl `drives=` on `run`, `resume`, `play`, `states`, `stages`, `who_writes` (`peripherals.MODELS`); `debug`: awhbitahl `peripherals.attach` (vagrant-moses `Machine.attach_drive`) before the first checkpoint |
| Copied blocks at their run address, linked to their load-image source | awhbitahl `Facts.copy_pcs` of the observing pass, each copy keyed by its storing instruction and mapping (joined over the stages for a program), without those stored by the KERNAL or BASIC ROM while mapped (`run.copies`; `Facts.copies` where a trace has no `copy_pcs`) as dejennings `Copy`s through `cli.FrontEnd.copies`, placed by dejennings (`loaded at $XXXX`) |
| What each drive's CPU ran, uploaded `M-W`/`M-E` code included | awhbitahl `Facts.drives` (`{unit: Facts}` in the drive's address space) of the observing pass |
| A drive's RAM at the run's end | awhbitahl `RunState.drives` (`{unit: peripherals.DriveState}`: `ram` from address 0, registers) of the end state; a `.sid`'s per song from `freerun.play(..., end=True)`, the observing pass itself |
| A drive's address space listed (`driveUNIT`) | dejennings `Image(space=MODEL).place(0, ram)` (the space's ROM range from `space.space(MODEL).rom`, its ROM code by `--roms` from `verified_roms`), `listing.facts_oracle` of the drive's `Facts.drives[unit]`, through `cli.FrontEnd.spaces` into `sections.listings(spaces=...)`; a drive whose starts all lie in its DOS ROM is not listed |
| A snapshot's chip state on resume | awhbitahl `freerun.resume`, `states`, `stages`, `who_writes` with `chips=` (the snapshot's bytes, checked by vagrant-moses `vsf.chips`); `debug`: vagrant-moses `vsf.machine` |
| Value search at cuts (`where`) | awhbitahl `freerun.cut`, `freerun.states(at=...)`, `freerun.where` |
| Who wrote a range up to a cut (`who-writes`) | awhbitahl `freerun.who_writes` (`WhoWrites`: `last`, `log`, `dropped`) |
| The run's end state, a jammed CPU | awhbitahl `freerun.stages(..., end=True)`: the stages and the end `RunState` (registers, `$00`/`$01`, RAM, `jammed`, beam, drives) from one replay |
| The end state's facts, each address by its last generation | dejennings `end_facts` over awhbitahl `freerun.stages` |
| Stages and their listings (`--stages`) | awhbitahl `freerun.stages` (`Stage`: cut `pc`, `cycle`, `end`, `facts`, `state`) into dejennings `cli.FrontEnd.stages`, read by `sections.Stage.of` and listed by `sections.listings(stages=...)` |
| Start states, certified facts | awhbitahl `provenance.starts`; `facts.certify(..., values=True, calls=[N or None per state], workers=N)`, one call over every song (awhbitahl 0.8.0's planned pipeline) through `jennings_handler.workers.certify`; `--workers` its threads (awhbitahl 0.8.11) |
| Memory objects, presentation extents | darc-cyty `extents.layout(...).extents()` (device names from vagrant-moses `regnames.lookup`) |
| BASIC RSID | pypsid `SidHeader.is_basic` |
| Coverage listings and sites | `jennings_handler.listing` (dejennings `descend`, `text`), awhbitahl's coverage sidecars and `runfacts.certify(..., calls=N).accesses` (length mode) |
| Commands, descent, listing, source, round trip | dejennings `cli.main(loader=..., front=...)` |
| Debug session: boot, place, enter | vagrant-moses `kernal.boot`, `kernal.load_prg`, `Machine.reset`, `roms.rom_less` (`--stub`) |
| CRT cartridges, static | vagrant-moses `cartridge.read_crt` (`Cartridge`, `Chip`, `HW_TYPES`); the app places each chip by window and bank (`media.windows`) as dejennings `Image`s, bank 0 the image and the others through `cli.FrontEnd.spaces`; entries from the CBM80 signature or the Ultimax vectors |
| CRT in `debug` | vagrant-moses `Machine.attach_cartridge`, `reset`, `cart_state`, `cartridge_freeze`, `pages` (the cartridge's pages are `None`), `Stop.bank`, the `roml`/`romh`/`open` chips; the cartridge in `clone()` and `digest()` |
| TAP in `debug` | vagrant-moses `tape.parse_tap`, `Machine.insert_tape`, `eject_tape` (rewind), `tape_play`, `tape_stop`, `tape_button`, `tape_position`, `tape_length`, `tape_motor`; the tape in `clone()` and `digest()`; a key or freeze starts new `Checkpoints` |
| `--run`, the queries, `ask` and `sidtrace` on a CRT or a TAP taken whole | awhbitahl `cartridge=`, `tape=` and `tape_play=` on `freerun.run`, `states`, `stages`, `who_writes` (`entry=None`: from the reset, or from `READY`); a tape's keys `run.TAPE_KEYS` unless `--keys` types some; `sidtrace` resets with the cartridge (`freerun.boot`'s reset) or presses the tape's PLAY (the run host's `buttons`); `run.runnable` refuses a hardware type vagrant-moses does not run (`cartridge.HW_TYPES`); a file picked from a TAP runs as a PRG |
| A cartridge run's banks, each with its facts | awhbitahl `Facts.banks` (the packed mappings of each start; vagrant-moses `cartridge.mapping`), read through the C64's PLA by `run.banked` into `(start, mapping)` views per bank; each bank but 0 a `media.cart_spaces` image whose oracle is `run.keyed` of its views (awhbitahl `Facts.bank_edges`, `bank_fetches`, `bank_accesses`, an edge belonging to the mapping it leaves) through `cli.FrontEnd.spaces`; the C64's listing the end state (or each stage, `run.cart_stages`) with bank 0 over its windows and `run.keyed` of the other views |
| A synth side's explanation (`why side:`, `--synth` notes) | awhbitahl `synth.explain(got, branch, target)` (`synthexplain.Explanation`), the search's records in `Synthesized.evidence` (`synthexplain.Evidence`); both in the `--save` pickles |
| Step into, over, out, run to | vagrant-moses `Machine.run(limit, boundary=True)`, `drop_hits`, native `breakpoint` on the return or target pc |
| Breakpoints | vagrant-moses `Machine.breakpoint`, `clear_breakpoint`, `last_stop` (`"break"`); conditions in the app |
| Read and write watchpoints | vagrant-moses `Machine.watchpoint(..., dummy=)`, `clear_watchpoint`, `last_stop` (`targets`, `write`, `chip`), `pending_hits`, `pending_break`; conditions in the app |
| Who wrote this | vagrant-moses SMC `Recorder.watch`, `writes` (each row's `target`, `smc.TARGETS`), `writer` on a clone of the start (`Checkpoints.first()`) |
| Reverse step, seek (drives attached too) | jennings `replay.Checkpoints` (`step_back`, `seek`, `Nondeterministic`, `run=`, `pin_first`, `first()`, `start`) over vagrant-moses `Machine.clone()`, `digest()`, `run(limit, boundary=True)` |
| Registers, beam, banked memory | vagrant-moses `mpu`, `beam`, `memmap.region`, `Program.ldio`, the ROMs by base |
| Profile | vagrant-moses native call-stack profile (`profile_arm`, `profile`: `profile.Profile` `routines`, `routine_raster`; `profile_disarm`); routine names from `roms.KERNAL_ROUTINES`, `BASIC_ROUTINES` |
| Disassembly in the session | dejennings `insn_text` |
| The current CPU: a drive's registers and memory | vagrant-moses `Machine.drive_cpu`, `drive_read`; its names and views from dejennings `space.space(MODEL)` (`hardware_name`, `region`) |
| Drive breakpoints and watchpoints | vagrant-moses `Machine.drive_breakpoint`, `drive_clear_breakpoint`, `drive_watchpoint(..., dummy=)`, `drive_watchpoints`, `drive_clear_watchpoint`; `last_stop` (`unit`, `chip` from `machine.DRIVE_CHIPS`, `cycle` the drive's), `pending_hits(unit)`, `pending_break(unit)`, `drop_hits(unit)`; conditions in the app |
| Drive step, over, out, run to | vagrant-moses `drive_step(unit, limit)` (`Stop.reason` `step` or `interrupt`), `pending_step(unit)`, `drop_hits(unit)`; a drive breakpoint for `until` and `next`'s return |
| Checkpoints at drive stops | jennings `Checkpoints(run=...)`: a replay reaching such a checkpoint's C64 cycle runs to it by vagrant-moses `run_until_drive(unit, cycle, limit)` |
| Drive reverse step | vagrant-moses `drive_history_arm`, `drive_history` on the live machine (kept across replays), else on a clone of a checkpoint run to the drive's cycle (`run_until_drive`); jennings `Checkpoints.seek`, then `run_until_drive` to the target |
| VICE binary-monitor server (`serve`, `debug`'s `serve`) | vagrant-moses `binmon.serve` on the session's machine; a client's changes start new `Checkpoints` |
| Who wrote a drive byte | vagrant-moses `drive_watchpoint(unit, addr, addr, "w", dummy=True)` on a clone of the start (`Checkpoints.first()`) |

The app's `Front` is a dejennings `cli.FrontEnd`: it adds the app's options to dejennings'
parser and help, loads with the app's loader, and with `--run` gives dejennings the oracle of
the run's facts and darc-cyty's extents, after `--entry` and `--overlay` apply. For a program
that is not a `.sid` the oracle is dejennings' `end_facts` of the run's stages, and it also
takes the run's end state as the image's memory and reports it on
stderr; with `--stages` it gives dejennings the run's stages instead of the oracle. The run's
interrupt entries are named by their kind in the oracle and each stage's oracle, and as entries
of the image for `--linear`, which takes no oracle; their beams are `Front.notes`, a comment on
the handler's row and its `info` entry line, with the beams of each I/O access on the
accessing instruction's row. The run's copies are `Front.copies`, added to `--copy`'s. Each
drive that ran code outside its DOS ROM is `Front.spaces`, listed from its RAM at the run's end
once, after the stages with `--stages` (dejennings lists another space once, not per stage);
a cartridge run's banks but 0 come before them, each with the facts of the starts it ran. `--keys`, `--joy`, `--restore` and `--freeze` give `jennings_handler.inputs`
one list of input events in frames, placed in cycles by the image's clock for each run (a
freeze stays in frames, which awhbitahl counts) and for the `debug` session. `--drive` and `--no-drive` give `jennings_handler.drives` one list of
drives next to it, led by the disk image the program was loaded from in drive 8. `where` and
`who-writes` are the app's own commands, dispatched before dejennings' parser as `debug` is: dejennings' `FrontEnd` adds options to its commands but no commands.

## Library hooks wanted

| Library | Hook | Why |
|---|---|---|
| vagrant-moses | the freeze button and tape keys as scheduled input events (`schedule_inputs`) | they act on the live machine outside any replay, so the session's reverse history restarts after each |
| vagrant-moses | `tape_rewind` (or a tape position setter) | `tape rewind` ejects and inserts the tape again |
| vagrant-moses | `run_until_drive(unit, cycle, limit)` stopping the C64 at its first instruction start at or after `limit`, as `run(limit, boundary=True)` does | it stops at the first one after it, so a replay passes `limit - 1` |
| vagrant-moses | a way to drop a drive's waiting step or run to a cycle without its waiting hits | `drop_hits(unit)` drops both, so the app drops a step left waiting only when no hit waits |
| vagrant-moses | `binmon.serve` reporting the port it bound (port 0), or taking a bound listener | the tests pick a free port and bind it again |
| vagrant-moses | the PLA's chip and bank for an address under a packed cartridge mapping (vagrant-moses#124) | awhbitahl keys facts by mapping, not chip, so the app decodes the mapping itself (`run._chips`) |
| dejennings | `FrontEnd.notes` per listing key (or notes carried with each of `FrontEnd.spaces`) | `cli._listings` puts one `{address: notes}` on every listing of the image's space, so a cartridge bank's listing shows every bank's beam notes at its addresses although `run.beams(facts, views)` gives each bank's own (awhbitahl 0.8.12 `bank_io_beams`, `bank_entry_beams`) |
| darc-cyty | a layout of awhbitahl's port-banked facts (`runfacts.certify(..., machine=)`, which gives no `slots` or value facts) | play is certified flat, so a tune that switches `$01` to play from RAM under a ROM is certified as if that RAM were always mapped |
