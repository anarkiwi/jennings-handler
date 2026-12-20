# Design

jennings-handler is a consumer in the stack (deity-informant docs/stack.md). It has no analysis
of its own. Each capability it presents belongs to a library:

| Step | Library call |
|---|---|
| Open containers | vagrant-moses `media.iter_prgs`, GCR disk images (G64, G71, NIB, NBZ, P64), SCP and IMD included; `images.disks.sniff` names a disk image's kind |
| KryoFlux stream sets (a directory, a stream file's set, a zip's) | vagrant-moses `images.kryoflux.stream_name`, `stream_sets` group the stream files; `media.gcr_sectors` of the set's `{name: bytes}` gives its D64 for `media.iter_prgs` |
| A disk image's disk, for its drive | vagrant-moses `images.disks.load` (`Disk`, `MfmDisk` for a D81 or IMD; a KryoFlux set's `{name: bytes}`), kept as `Image.disk`, with its model from `images.disks.DRIVE_MODELS` |
| Track map (`tracks`) | vagrant-moses `images.image.loads` (`from_kryoflux` over `images.disks.parse` for a stream set) into a `DiskImage`, `images.diskmap.disk_map` (`DiskMap.tracks` survey rows, `regions` with `Kind`, `KIND_CLASS`, `Stability`), `image.track_name`, `gcr.sectors_per_track`, `sector.SectorError.dos_code` |
| Read a `.sid` | pypsid `SidFile.parse` |
| The `$01` a PSID entry runs under | vagrant-moses `c64.psid_iomap` |
| A player's `JMP` slot table at the load address as `slot` entries (optional, `[sid]` extra) | pysidtracker `slots.add_slots` |
| PRG, snapshot, dump, raw | dejennings `load`, `load_bytes`, `Image` |
| Free-running observed facts | awhbitahl `freerun.run`, `resume`, `play` on vagrant-moses' machine and ROMs |
| Interrupt entries named `irq`/`nmi`, their beams | awhbitahl `Facts.entries` (from the run's entry events) as dejennings `Oracle.entry_kinds` (`sections.Stage.of` and `end_facts` for a program, `listing.facts_oracle` for a `.sid`) and `Image.entry` (for `--linear`); `Facts.entry_beams` as `cli.FrontEnd.notes` on the handler's row and `info` entry line |
| The beam of each I/O access | awhbitahl `Facts.io_beams` as `cli.FrontEnd.notes` on the accessing instruction's row |
| Keys, joysticks and RESTORE (`--keys`, `--joy`, `--restore`) | vagrant-moses `inputs.petscii`, `key_events`, `normalise`, the `JOY_*` bits; awhbitahl `freerun.frame_cycles` and `inputs=` on `run`, `resume`, `play`, `states`, `stages`, `who_writes`; `debug`: vagrant-moses `Machine.schedule_inputs` |
| Drives on the serial bus (`--drive`, `--no-drive`, a disk image's own drive 8) | awhbitahl `drives=` on `run`, `resume`, `play`, `states`, `stages`, `who_writes` (`peripherals.MODELS`); `debug`: awhbitahl `peripherals.attach` (vagrant-moses `Machine.attach_drive`) before the first checkpoint |
| Copied blocks at their run address, linked to their load-image source | awhbitahl `Facts.copies` of the observing pass (joined over the stages for a program) as dejennings `Copy`s through `cli.FrontEnd.copies`, placed by dejennings (`loaded at $XXXX`) |
| What each drive's CPU ran, uploaded `M-W`/`M-E` code included | awhbitahl `Facts.drives` (`{unit: Facts}` in the drive's address space) of the observing pass |
| A drive's RAM at the run's end | awhbitahl `RunState.drives` (`{unit: peripherals.DriveState}`: `ram` from address 0, registers) of the end state; a `.sid`'s per song from `freerun.play(..., end=True)`, the observing pass itself |
| A drive's address space listed (`driveUNIT`) | dejennings `Image(space=MODEL).place(0, ram)` (the space's ROM range from `space.space(MODEL).rom`, its ROM code by `--roms` from `verified_roms`), `listing.facts_oracle` of the drive's `Facts.drives[unit]`, through `cli.FrontEnd.spaces` into `sections.listings(spaces=...)`; a drive whose starts all lie in its DOS ROM is not listed |
| A snapshot's chip state on resume | awhbitahl `freerun.resume`, `states`, `stages`, `who_writes` with `chips=` (the snapshot's bytes, checked by vagrant-moses `vsf.chips`); `debug`: vagrant-moses `vsf.machine` |
| Value search at cuts (`where`) | awhbitahl `freerun.cut`, `freerun.states(at=...)`, `freerun.where` |
| Who wrote a range up to a cut (`who-writes`) | awhbitahl `freerun.who_writes` (`WhoWrites`: `last`, `log`, `dropped`) |
| The run's end state, a jammed CPU | awhbitahl `freerun.stages(..., end=True)`: the stages and the end `RunState` (registers, `$00`/`$01`, RAM, `jammed`, beam, drives) from one replay |
| The end state's facts, each address by its last generation | dejennings `end_facts` over awhbitahl `freerun.stages` |
| Stages and their listings (`--stages`) | awhbitahl `freerun.stages` (`Stage`: cut `pc`, `cycle`, `end`, `facts`, `state`) into dejennings `cli.FrontEnd.stages`, read by `sections.Stage.of` and listed by `sections.listings(stages=...)` |
| Start states, certified facts | awhbitahl `provenance.starts`; `facts.certify(..., values=True, calls=[N or None per state])`, one call over every song (awhbitahl 0.8.0's planned pipeline) |
| Memory objects, presentation extents | darc-cyty `extents.layout(...).extents()` (device names from vagrant-moses `regnames.lookup`) |
| BASIC RSID | pypsid `SidHeader.is_basic` |
| Coverage listings and sites | `jennings_handler.listing` (dejennings `descend`, `text`), awhbitahl's coverage sidecars and `runfacts.certify(..., calls=N).accesses` (length mode) |
| Commands, descent, listing, source, round trip | dejennings `cli.main(loader=..., front=...)` |
| Debug session: boot, place, enter | vagrant-moses `kernal.boot`, `kernal.load_prg`, `Machine.reset`, `roms.rom_less` (`--stub`) |
| CRT cartridges, static | vagrant-moses `cartridge.read_crt` (`Cartridge`, `Chip`, `HW_TYPES`); the app places each chip by window and bank (`media.windows`) as dejennings `Image`s, bank 0 the image and the others through `cli.FrontEnd.spaces`; entries from the CBM80 signature or the Ultimax vectors |
| CRT and TAP inside zip and gzip | the app's own walk (`media.found`): vagrant-moses `media.iter_prgs` reads any `C64` signature as a T64 |
| CRT in `debug` | vagrant-moses `Machine.attach_cartridge`, `reset`, `cart_state`, `cartridge_freeze`, `pages` (the cartridge's pages are `None`), `Stop.bank`, the `roml`/`romh`/`open` chips; the cartridge in `clone()` and `digest()` |
| TAP in `debug` | vagrant-moses `tape.parse_tap`, `Machine.insert_tape`, `eject_tape` (rewind), `tape_play`, `tape_stop`, `tape_button`, `tape_position`, `tape_length`, `tape_motor`; the tape in `clone()` and `digest()`; a key or freeze starts new `Checkpoints` |
| `--run` and the queries on a CRT or TAP | refused (`run.runnable`): awhbitahl `freerun` takes no cartridge or tape ([awhbitahl#56](https://github.com/anarkiwi/awhbitahl/issues/56)) |
| Step into, over, out, run to | vagrant-moses `Machine.run(limit, boundary=True)`, `drop_hits`, native `breakpoint` on the return or target pc |
| Breakpoints | vagrant-moses `Machine.breakpoint`, `clear_breakpoint`, `last_stop` (`"break"`); conditions in the app |
| Read and write watchpoints | vagrant-moses `Machine.watchpoint(..., dummy=)`, `clear_watchpoint`, `last_stop` (`targets`, `write`, `chip`), `pending_hits`, `pending_break`; conditions in the app |
| Who wrote this | vagrant-moses SMC `Recorder.watch`, `writes` (each row's `target`, `smc.TARGETS`), `writer` on a clone of the start (`Checkpoints.first()`) |
| Reverse step, seek (drives attached too) | jennings `replay.Checkpoints` (`step_back`, `seek`, `Nondeterministic`, `run=`, `pin_first`, `first()`, `start`) over vagrant-moses `Machine.clone()`, `digest()`, `run(limit, boundary=True)` |
| Registers, beam, banked memory | vagrant-moses `mpu`, `beam`, `memmap.region`, `Program.ldio`, the ROMs by base |
| Profile | vagrant-moses `set_decode_hook`, `beam`; routine names from `roms.KERNAL_ROUTINES`, `BASIC_ROUTINES` |
| Disassembly in the session | dejennings `insn_text` |
| The current CPU: a drive's registers and memory | vagrant-moses `Machine.drive_cpu`, `drive_read`; its names and views from dejennings `space.space(MODEL)` (`hardware_name`, `region`) |
| Drive breakpoints and watchpoints | vagrant-moses `Machine.drive_breakpoint`, `drive_clear_breakpoint`, `drive_watchpoint(..., dummy=)`, `drive_watchpoints`, `drive_clear_watchpoint`; `last_stop` (`unit`, `chip` from `machine.DRIVE_CHIPS`, `cycle` the drive's), `pending_hits(unit)`, `pending_break(unit)`, `drop_hits(unit)`; conditions in the app |
| Drive step, over, out, run to | vagrant-moses drive breakpoints on every address the next instruction may start at (`drivecpu.next_pcs` over dejennings `decode`), `Machine.run(limit, boundary=True)`, `drop_hits(unit)` |
| Drive reverse step | jennings `Checkpoints` (`saved` clones, `seek`) and the drive step on a clone; a drive breakpoint on the target, matched by its drive cycle |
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
once, after the stages with `--stages` (dejennings lists another space once, not per stage). `--keys`, `--joy` and `--restore` give `jennings_handler.inputs`
one list of input events in frames, placed in cycles by the image's clock for each run and for
the `debug` session. `--drive` and `--no-drive` give `jennings_handler.drives` one list of
drives next to it, led by the disk image the program was loaded from in drive 8. `where` and
`who-writes` are the app's own commands, dispatched before dejennings' parser as `debug` is: dejennings' `FrontEnd` adds options to its commands but no commands.

## Library hooks wanted

| Library | Hook | Why |
|---|---|---|
| vagrant-moses | a native call-stack profile: cycles per `JSR` target or interrupt entry and per raster line | `profile` attributes cycles in a Python decode hook |
| vagrant-moses | a drive step: run until drive UNIT starts its next instruction, as `run(cycle + 1, boundary=True)` does for the C64 | a drive step sets drive breakpoints on the 6502 successors the app works out (`drivecpu.next_pcs`) |
| vagrant-moses | a drive instruction trace on a `Machine` (starts and cycles, as the standalone `Drive(trace=True)` gives) | a drive's `back` lists its instruction starts by stepping a clone one instruction at a time |
| vagrant-moses | `media.iter_prgs` that yields a CRT or TAP image whole instead of reading it as a T64 | the app walks zip and gzip itself for them (`media.found`) and drops the T64 leaves read from them |
| vagrant-moses | the freeze button and tape keys as scheduled input events (`schedule_inputs`) | they act on the live machine outside any replay, so the session's reverse history restarts after each |
| vagrant-moses | `tape_rewind` (or a tape position setter) | `tape rewind` ejects and inserts the tape again |
