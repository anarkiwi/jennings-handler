# Design

jennings-handler is a consumer in the stack (deity-informant docs/stack.md). The handler combines
library facts into queries and reports. The libraries own CPU semantics, machine behavior
and file formats.

| Step | Library call |
|---|---|
| Replay history | vagrant-moses supplies mapped fetch rows and cartridge.chip_at. Cloudchaymber supplies instruction lengths (flow.graph.LEN) and addressing modes (flow.memory.INDEXED and flow.semantics.INDIRECT). The handler's fetch module groups successive versions at each PC. Alignment includes the PC in its key, while routine analysis compares versions within a site. |
| SID playback | pypsid supplies chip addresses and model codes. sidlog adapts saved image headers to vagrant-moses NativeSid devices and merges their writes by cycle. As in sidhost.InterruptHost, unspecified or dual-model secondary chips inherit the primary playback model. |
| Program display | vagrant-moses `freerun.capture_frame` uses the stage replay launch sequence and `raster.capture` to retain the last complete raster and its setup writes. |
| Open containers | vagrant-moses `media.iter_prgs(..., disks=False, tapes=...)`: a CRT whole, a TAP's KERNAL files (`debug`, `serve` and every run, `load.load_run`: the TAP whole, a KERNAL file only by `--file`); `images.disks.sniff` names a disk image's kind |
| KryoFlux stream sets (a directory, a stream file's set, a zip's) | vagrant-moses `images.kryoflux.stream_name`, `stream_sets` group the stream files into the set's `{name: bytes}` |
| A disk image's files and disk, for its drive | vagrant-moses `images.disks.load` (`Disk`, `MfmDisk` for a D81 or IMD; a KryoFlux set's `{name: bytes}`), decoded once: `media.iter_prgs` of that `Disk` lists its files, and a file keeps it as `Image.disk`, with its model from `images.disks.DRIVE_MODELS` |
| Track map (`tracks`) | vagrant-moses `images.image.loads` (`from_kryoflux` over `images.disks.parse` for a stream set) into a `DiskImage`, or an `images.mfmcap.MfmDisk` for a D81 or IMD; `images.diskmap.disk_map` (`DiskMap.tracks` survey rows, a 1581's per cylinder and head; `regions` with `Kind`, `KIND_CLASS`, `Stability`), `image.track_name`, `gcr.sectors_per_track`, `sector.SectorError.dos_code` |
| Read a `.sid` | pypsid `SidFile.parse` |
| The `$01` a PSID entry runs under | vagrant-moses `c64.psid_iomap` |
| A player's `JMP` slot table at the load address as `slot` entries (optional, `[sid]` extra) | pysidtracker `slots.add_slots` |
| PRG, snapshot, dump, raw | dejennings `load`, `load_bytes`, `Image` |
| Free-running observed facts | vagrant-moses `freerun.run`, `resume`, `play` (a `.sid`'s songs in one call, `cia_songs` from pypsid `cia_speed`, `frames={song: N}` in video frames with `--songlengths`) on vagrant-moses' machine and ROMs |
| Interrupt entries named `irq`/`nmi`, their beams | deity-informant-evidence `Facts.entries` (from the run's entry events) as dejennings `Oracle.entry_kinds` (`sections.Stage.of` and `end_facts` for a program, `listing.facts_oracle` for a `.sid`) and `Image.entry` (for `--linear`); `Facts.entry_beams` as `cli.FrontEnd.notes` on the handler's row and `info` entry line |
| The beam of each I/O access | deity-informant-evidence `Facts.io_beams` as `cli.FrontEnd.notes` on the accessing instruction's row |
| Keys, joysticks, RESTORE and the freeze button (`--keys`, `--joy`, `--restore`, `--freeze`) | vagrant-moses `inputs.petscii`, `key_events`, `normalise`, the `JOY_*` bits; `freerun.frame_cycles` and `inputs=` on `run`, `resume`, `play`, `states`, `stages`, `who_writes` (a `(frame, "freeze")` counted in frames, every other event in cycles: `inputs.scheduled`); `debug`: vagrant-moses `Machine.schedule_inputs` |
| Drives on the serial bus (`--drive`, `--no-drive`, a disk image's own drive 8) | vagrant-moses `drives=` on `run`, `resume`, `play`, `states`, `stages`, `who_writes` (`peripherals.MODELS`); `debug`: vagrant-moses `peripherals.attach` (`Machine.attach_drive`) before the first checkpoint |
| Copied blocks at their run address, linked to their load-image source | deity-informant-evidence `Facts.copy_pcs` of the observing pass, each copy keyed by its storing instruction and mapping (joined over the stages for a program), without those stored by the KERNAL or BASIC ROM while mapped (`run.copies`; `Facts.copies` where a trace has no `copy_pcs`) as dejennings `Copy`s through `cli.FrontEnd.copies`, placed by dejennings (`loaded at $XXXX`) |
| What each drive's CPU ran, uploaded `M-W`/`M-E` code included | deity-informant-evidence `Facts.drives` (`{unit: Facts}` in the drive's address space) of the observing pass |
| A drive's RAM at the run's end | vagrant-moses `RunState.drives` (`{unit: peripherals.DriveState}`: `ram` from address 0, registers) of the end state; a `.sid`'s per song from `freerun.play(..., end=True)`, the observing pass itself |
| The facts an image does not show, for a listing without a run (`run.image_oracle`) | `run.keyed` of the starts vagrant-moses `cartridge.chip_at` puts in RAM (deity-informant-evidence `Facts.bank_fetches`), without the edges `dejennings.decode` shows |
| A drive's address space listed (`driveUNIT`) | dejennings `Image(space=MODEL).place(0, ram)` (the space's ROM range from `space.space(MODEL).rom`, its ROM code by `--roms` from `verified_roms`), `listing.facts_oracle` of the drive's `Facts.drives[unit]`, through `cli.FrontEnd.spaces` into `sections.listings(spaces=...)`; a drive whose starts all lie in its DOS ROM is not listed |
| A snapshot's chip state on resume | vagrant-moses `freerun.resume`, `states`, `stages`, `who_writes` with `chips=` (the snapshot's bytes, checked by `vsf.chips`); `debug`: `vsf.machine` |
| The machine at each cut (`run.states`) | vagrant-moses `freerun.cut`, `freerun.states(at=...)` |
| Value search at cuts (`where`) | vagrant-moses `freerun.where` over those states |
| Who wrote a range up to a cut (`who-writes`) | vagrant-moses `freerun.who_writes` (`WhoWrites`: `last`, `log`, `dropped`) |
| The run's end state, a jammed CPU | vagrant-moses `freerun.stages(..., end=True)`: the stages and the end `RunState` (registers, `$00`/`$01`, RAM, `jammed`, beam, drives) from one replay |
| The end state's facts, each address by its last generation | dejennings `end_facts` over vagrant-moses `freerun.stages` |
| Stages and their listings (`--stages`) | vagrant-moses `freerun.stages` (`Stage`: cut `pc`, `cycle`, `end`, `facts`, `state`) into dejennings `cli.FrontEnd.stages`, read by `sections.Stage.of` and listed by `sections.listings(stages=...)` |
| Start states, certified facts | `song.starts` supplies a vagrant-moses C64 to deity-informant-evidence `provenance.starts`. `workers.certify` uses `runfacts.certify` for flat play and `runfacts.certify(machine=...)` with vagrant-moses page maps for banked play. |
| Disk directory and file creation | vagrant-moses `media.read_directory`, `format`, `write_file` and `write_p00` |
| Observed data types | `deity_informant.memory_adapter.typed.rows` on end or stage facts, plus mapped colour RAM from `Facts.io_beams` |
| Memory objects, presentation extents | `deity_informant.memory_adapter.extents.layout(...).extents()` (device names from vagrant-moses `regnames.lookup`) |
| BASIC RSID | pypsid `SidHeader.is_basic` |
| Coverage listings and sites | `jennings_handler.listing` (dejennings `descend`, `text`), deity-informant-evidence's coverage sidecars and `runfacts.certify(..., calls=N).accesses` (length mode) |
| Commands, descent, listing, source, round trip | dejennings `cli.main(loader=..., front=...)` |
| Debug session: boot, place, enter | vagrant-moses `kernal.boot`, `kernal.load_prg`, `Machine.reset`, `roms.rom_less` (`--stub`) |
| CRT cartridges, static | vagrant-moses `cartridge.read_crt` (`Cartridge`, `Chip`, `HW_TYPES`); the app places each chip by window and bank (`media.windows`) as dejennings `Image`s, bank 0 the image and the others through `cli.FrontEnd.spaces`; entries from the CBM80 signature or the Ultimax vectors |
| CRT in `debug` | vagrant-moses `Machine.attach_cartridge`, `reset`, `cart_state`, `cartridge_freeze`, `pages` (the cartridge's pages are `None`), `Stop.bank`, the `roml`/`romh`/`open` chips; the cartridge in `clone()` and `digest()` |
| TAP in `debug` | vagrant-moses `tape.parse_tap`, `Machine.insert_tape`, `tape_seek`, `tape_play`, `tape_stop`, `tape_button`, `tape_position`, `tape_length`, `tape_motor`; the tape in `clone()` and `digest()`; each checkpoint replays tape controls and freeze through `schedule_inputs` |
| `--run`, the queries, `ask` and `sidtrace` on a CRT or a TAP taken whole | vagrant-moses `cartridge=`, `tape=` and `tape_play=` on `freerun.run`, `states`, `stages`, `who_writes` (`entry=None`: from the reset, or from `READY`); a tape's keys `run.TAPE_KEYS` unless `--keys` types some; `sidtrace` resets with the cartridge (`freerun.boot`'s reset) or presses the tape's PLAY (the run host's `buttons`); `run.runnable` refuses a hardware type vagrant-moses does not run (`cartridge.HW_TYPES`); a file picked from a TAP runs as a PRG |
| A cartridge run's banks, each with its facts | deity-informant-evidence `Facts.banks` (the packed mappings of each start; vagrant-moses `cartridge.mapping`), read through the C64's PLA by `run.banked` into `(start, mapping)` views per bank; each bank but 0 a `media.cart_spaces` image whose oracle is `run.keyed` of its views (deity-informant-evidence `Facts.bank_edges`, `bank_fetches`, `bank_accesses`, an edge belonging to the mapping it leaves) through `cli.FrontEnd.spaces`; the C64's listing the end state (or each stage, `run.cart_stages`) with bank 0 over its windows and `run.keyed` of the other views |
| A synth side's explanation (`why side:`, `--synth` notes) | deity-informant-evidence `synth.explain(got, branch, target)` (`synthexplain.Explanation`), the search's records in `Synthesized.evidence` (`synthexplain.Evidence`); both in the `--save` pickles |
| Step into, over, out, run to | vagrant-moses `Machine.run(limit, boundary=True)`, `drop_hits`, native `breakpoint` on the return or target pc |
| Breakpoints | vagrant-moses `Machine.breakpoint`, `clear_breakpoint`, `last_stop` (`"break"`); conditions in the app |
| Read and write watchpoints | vagrant-moses `Machine.watchpoint(..., dummy=)`, `clear_watchpoint`, `last_stop` (`targets`, `write`, `chip`), `pending_hits`, `pending_break`; conditions in the app |
| Who wrote this | vagrant-moses SMC `Recorder.watch`, `writes` (each row's `target`, `smc.TARGETS`), `writer` on a clone of the start (`Checkpoints.first()`) |
| Reverse step, seek (drives attached too) | jennings `replay.Checkpoints` (`seek`, `run=`, `pin_first`, `first()`, `start`) over vagrant-moses `Machine.history_arm`, `history`, `clone()`, `digest()`, `run(limit, boundary=True)` |
| Registers, beam, banked memory | vagrant-moses `mpu`, `beam`, `memmap.region`, `Program.ldio`, the ROMs by base |
| Profile | vagrant-moses native call-stack profile (`profile_arm`, `profile`: `profile.Profile` `routines`, `routine_raster`; `profile_disarm`); routine names from `roms.KERNAL_ROUTINES`, `BASIC_ROUTINES` |
| Disassembly in the session | dejennings `insn_text` |
| The current CPU: a drive's registers and memory | vagrant-moses `Machine.drive_cpu`, `drive_read`; its names and views from dejennings `space.space(MODEL)` (`hardware_name`, `region`) |
| Drive breakpoints and watchpoints | vagrant-moses `Machine.drive_breakpoint`, `drive_clear_breakpoint`, `drive_watchpoint(..., dummy=)`, `drive_watchpoints`, `drive_clear_watchpoint`; `last_stop` (`unit`, `chip` from `machine.DRIVE_CHIPS`, `cycle` the drive's), `pending_hits(unit)`, `pending_break(unit)`, `drop_hits(unit)`; conditions in the app |
| Drive step, over, out, run to | vagrant-moses `drive_step(unit, limit)` (`Stop.reason` `step` or `interrupt`), `pending_step(unit)`, `drop_hits(unit, hits=False)`; a drive breakpoint for `until` and `next`'s return |
| Checkpoints at drive stops | jennings `Checkpoints(run=...)`: a replay reaching such a checkpoint's C64 cycle runs to it by vagrant-moses `run_until_drive(unit, cycle, limit)` |
| Drive reverse step | vagrant-moses `drive_history_arm`, `drive_history` on the live machine (kept across replays), else on a clone of a checkpoint run to the drive's cycle (`run_until_drive`); jennings `Checkpoints.seek`, then `run_until_drive` to the target |
| VICE binary-monitor server (`serve`, `debug`'s `serve`) | vagrant-moses `binmon.serve(ready=...)` on the session's machine; a client's changes start new `Checkpoints` |
| Who wrote a drive byte | vagrant-moses `drive_watchpoint(unit, addr, addr, "w", dummy=True)` on a clone of the start (`Checkpoints.first()`) |

The app's `Front` is a dejennings `cli.FrontEnd`: it adds the app's options to dejennings'
parser and help, loads with the app's loader, and with `--run` gives dejennings the oracle of
the run's facts and deity-informant-memory's extents, after `--entry` and `--overlay` apply. For a program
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
freeze stays in frames, which `freerun` counts) and for the `debug` session. `--drive` and `--no-drive` give `jennings_handler.drives` one list of
drives next to it, led by the disk image the program was loaded from in drive 8. `where` and
`who-writes` are the app's own commands, dispatched before dejennings' parser as `debug` is: dejennings' `FrontEnd` adds options to its commands but no commands.
