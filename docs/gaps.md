# Gaps

The gaps between jennings-handler and a first-choice C64 reverse-engineering tool, with their
state. D are disassembler gaps, G debugger gaps, P copy-protection and obfuscation gaps. The
owner follows deity-informant docs/stack.md *Placing a capability*; "app" is jennings-handler.

State: **done** (on a library's main and used by the app) · **library** (on a library's main, not
yet used by the app) · **open PR** · **branch** (work in progress, no PR) · **open** (nobody on it).

## Disassembler

| # | Gap | Owner | State |
|---|---|---|---|
| D1 | Descent fast by default: prove only the branch sides that change the listing, a flags-only proof tier, a native `semantics.image` | dejennings, cloudchaymber | done (cloudchaymber 0.16.0 native image, table resolution and index-range analysis; dejennings 0.3.3; p99 under 1 s on the HVSC sample, [hvsc.md](hvsc.md)) |
| D2 | Containers: zip, gz, D64/D71/D81, T64, P00, a TAP's KERNAL files | vagrant-moses `media`, app | done |
| D2 | CRT cartridges (ROML/ROMH banks) | vagrant-moses `cartridge.read_crt`, app | done (vagrant-moses 0.45.0: a `.crt`, bare or in zip/gz, lists bank 0 as `c64` and each other bank as `romlN`/`romhN`, see P13); done for runs (awhbitahl 0.8.8 `Facts.banks`: `--run` lists each bank with the facts of the starts it ran, bank 0 in the `c64` listing over the end state) |
| D3 | Run, then disassemble with the observed facts | awhbitahl `freerun`, app `--run` | done |
| D4 | Unpacking: run until the program executes bytes it wrote | awhbitahl, dejennings | done (P1, P2: the end state as the image, `--stages`) |
| D5 | Comments, data types, named extents and labels in a project file; label export (VICE `.vs`, ACME, KickAss) | dejennings | open |
| D6 | KickAss, 64tass and ca65 output, each round trip proven in CI | dejennings | open |
| D7 | Inline data after `JSR` and callees that consume their return address | cloudchaymber, dejennings | open |
| D8 | Data typing: text, sprites, charsets, bitmaps, word and lo/hi tables | darc-cyty, dejennings | open (see P19) |
| D9 | Navigable output: HTML with linked labels and xrefs, CFG and call-graph `dot` | dejennings | open |
| D10 | Identification of packers, crunchers and players | app, pysidtracker | open (see P15) |
| D11 | Secondary address spaces (drive code, REU, cartridge banks) | dejennings | done for drive code (dejennings 0.2.0 `--space`, a run's drives listed, see P9); cartridge banks done statically (P13: each bank but 0 its own `romlN`/`romhN` listing, entries from the CBM80 or Ultimax vectors) and for runs (awhbitahl 0.8.8 `Facts.banks` read through the PLA: each bank's listing has the run facts of the starts fetched from its chip; awhbitahl 0.8.10 `Facts.bank_edges`, `bank_fetches`, `bank_accesses`: a start run from several banks takes into each listing only the edges, opcodes and accesses of that bank's mappings, an edge switching the bank the listing's it leaves); REU open |
| D13 | Unused primitives: `frontier.unreachable_static`, `vsa.resolve.replay`, KERNAL and BASIC routine names, `RAM_VECTORS`, offline ROMs | dejennings | done for ROM code (see P3); the rest open |
| D14 | `dis --run --songlengths` runs each song for its documented length ([#33](https://github.com/anarkiwi/jennings-handler/issues/33)) | awhbitahl (`freerun.play` frames per song, [awhbitahl#53](https://github.com/anarkiwi/awhbitahl/issues/53)), app | [done](analysis.md) (awhbitahl 0.8.8: every song in one `freerun.play(..., frames={song: N})`) |
| D15 | Certification of a multi-song `.sid` over parallel workers | awhbitahl (`runfacts.certify(..., workers=N)`), app | [done](usage.md#workers) (awhbitahl 0.8.9: `--workers N` or `auto` on `--run`, `why` and `ask`, the songs' distinct start states certified in up to N threads with the same output; awhbitahl `facts.certify` takes no `workers`, so the app calls `runfacts.certify` and sets `facts.ASSUMED` as `facts.certify(..., values=True)` does) |

## Debugger

| # | Gap | Owner | State |
|---|---|---|---|
| G1 | Session engine: load, boot, run, pause, step into/over/out, run to, registers and banked memory | app over vagrant-moses `kernal.boot`, `Program`, `beam` | done (`debug`, `jennings_handler.session`; each drive's CPU too, G11) |
| G2 | Breakpoints with conditions, memory watchpoints | vagrant-moses `Machine.breakpoint`, `Machine.watchpoint`/`last_stop`; app (expressions over registers, beam, banked memory, the access) | done (execute, read and write) |
| G3 | Reverse stepping and who wrote this byte | jennings `replay.Checkpoints` (`pin_first`: replays reach back to the session's start); vagrant-moses `clone`, `digest`, `run(limit, boundary=True)`, `Recorder.writer`/`watch` | done (drives attached included, vagrant-moses 0.40.0) |
| G4 | Live listing fed by the session's facts | app, dejennings (incremental descent) | open |
| G5 | VICE binary-monitor client (display, drives, real ROMs) | app | open |
| G6 | VICE binary-monitor server on the machine | vagrant-moses 0.46.0 `binmon.serve`; app | done (`serve IMAGE`, booted as `debug` boots it, loopback by default; `debug`'s `serve [PORT]` until QUIT, the reverse history anew after it) |
| G7 | DAP adapter for VS Code | app | open, after G1 |
| G8 | Symbols in: KickAss `.dbg`, VICE labels, ld65 debug info | dejennings | open |
| G9 | Proof-backed queries: is this side reachable and why, what can this cell hold here, does this routine repeat; synth facts in `--run` ([#34](https://github.com/anarkiwi/jennings-handler/issues/34)) | app over awhbitahl `synth` (`synth.explain`, [awhbitahl#54](https://github.com/anarkiwi/awhbitahl/issues/54)) and darc-cyty `synth_bounds` | [done](analysis.md) (awhbitahl 0.8.8 `synth.explain(got, branch, target)`, one `synthexplain.Explanation` merging the search's record and the side's operands: `why side:` prints how the search ended it, what decides it, the bytes it needs, its operands and stores, `--json` the whole record; `--synth` notes the search's kind; `--save` keeps `Synthesized.evidence`) |
| G10 | Profiler: cycles per routine and per raster line | vagrant-moses 0.46.0 native call-stack profile (`profile_arm`, `profile`, `profile_disarm`) | done (`profile`: its routines, calls and cycles are the former decode hook's, `tests/profref.py`; each cycle on its own raster line) |
| G11 | Drive-CPU debugging: a current CPU, drive breakpoints and watchpoints, step into/over/out, run to, reverse steps, who wrote, registers and memory in the drive's space | vagrant-moses 0.43.0 drive stops (`drive_breakpoint`, `drive_watchpoint`, `Stop.unit`), `drive_cpu`, `drive_read`; 0.46.0 `drive_step`, `run_until_drive`, `drive_history`; dejennings `space`; app (`cpu`) | done (`debug` `cpu UNIT`: native drive steps, a step into a handler stopping as `interrupt`; checkpoints at drive stops replayed by `run_until_drive`; reverse steps from the drive's history) |
| G12 | `why IMAGE QUERY`: what an address, an object's end or an instruction is, with each fact's origin ([#35](https://github.com/anarkiwi/jennings-handler/issues/35)) | app over darc-cyty (`because`, `Layout.dispatch`) and awhbitahl `factsources` | [done](analysis.md) |
| G13 | `--save DIR` snapshot of a run's facts and layout; `diff` of two snapshots ([#36](https://github.com/anarkiwi/jennings-handler/issues/36)) | app over awhbitahl `factsdiff` and darc-cyty | [done](analysis.md) |
| G14 | `ask IMAGE QUESTION`: yes/no answers by exit status, under another install (`--unlike`, `--stack`) or over a set (`--set`) ([#37](https://github.com/anarkiwi/jennings-handler/issues/37)) | app | [done](ask-reduce.md) |
| G15 | `reduce`: a delta-debugging `.sid` reducer under a test command, with manifest and replay ([#38](https://github.com/anarkiwi/jennings-handler/issues/38)) | app over awhbitahl | [done](ask-reduce.md) |
| G16 | `sidtrace`: per-frame SID writes of a `.sid` or PRG, and the first divergence of two ([#39](https://github.com/anarkiwi/jennings-handler/issues/39)) | vagrant-moses 0.46.0 (`NativeSid(pc=True)`, the writing pc), app | [done](analysis.md) |

## Protection and obfuscation

| # | Gap | Owner | State |
|---|---|---|---|
| P1 | Run state out of `freerun`: memory, CPU and chips at cuts and at the end; a jammed CPU and its PC | awhbitahl | done (awhbitahl 0.8.0 `freerun.states`, `RunState` with `jammed`: `--run` lists the end state's RAM and reports its CPU, port and beam, or the jam and its PC) |
| P2 | Facts and listings per stage, cut at the first execution of a written byte | awhbitahl, dejennings | done (awhbitahl 0.8.0 `freerun.stages` into dejennings `listings(stages=...)` through `FrontEnd.stages`, `--stages`; the end-state listing decodes each address by its last generation, dejennings 0.3.4 `end_facts`) |
| P3 | ROM code under `--run` named or listed from verified ROMs | dejennings | done (dejennings 0.2.0, `--roms`) |
| P4 | Copied blocks listed at their run address as `!pseudopc` | dejennings (presentation), vagrant-moses (a native origin recorder), then awhbitahl (`Facts.copies`) | done (awhbitahl 0.8.4 `Facts.copies` over vagrant-moses 0.42.0's copy provenance recorder, as dejennings `Copy`s through `FrontEnd.copies`: `--run` lists a copied block at its run address, `loaded at $XXXX`, in the end state and every stage) |
| P5 | Interrupt entries from entry events, not final vector values | awhbitahl, app | done for `--run` and `--stages` (awhbitahl 0.8.0 `Facts.entries` from the entry events, `irq` or `nmi`, as dejennings 0.3.5 `Oracle.entry_kinds`: `IRQ_XXXX`/`NMI_XXXX` in every stage and the end state) |
| P6 | Disk I/O on the machine: KERNAL serial to a drive, `M-W`/`M-E` uploads captured as drive memory | vagrant-moses, awhbitahl, app | done (P6a: awhbitahl 0.8.3 `drives=` on `freerun`'s runs, vagrant-moses `Machine.attach_drive` for `debug`: a program from a disk image runs with that disk in drive 8, `--drive` and `--no-drive` on `--run`, `--stages`, `where`, `who-writes` and `debug`; P6b: awhbitahl 0.8.4 `Facts.drives`, `M-W`/`M-E` code in `drives[8]`; awhbitahl 0.8.5 `RunState.drives`: `--run` lists the uploaded code in the drive's address space, see P9) |
| P7 | 1541/1571/1581 emulation | vagrant-moses | done (vagrant-moses 0.42.0 runs all three on the serial bus; `--drive UNIT:1581`) |
| P8 | Track-level media: G64, NIB/NBZ, P64, GCR decode, track statistics; a track map | vagrant-moses, app | done (vagrant-moses 0.44.0 `images.diskmap.disk_map`: `tracks IMAGE`, a command since dejennings' `info` has no section hook, one row per track that differs from clean DOS; flux and capture dumps, SCP, KryoFlux and IMD, picked from, run in drive 8 and mapped; vagrant-moses 0.46.0: D81 and IMD mapped per cylinder and head, a dump decoded once for its files and its drive's `Disk`) |
| P9 | Drive address space in listings | dejennings, awhbitahl | done (dejennings 0.2.0 `--space`, `FrontEnd.spaces`; awhbitahl 0.8.5 `RunState.drives`: `--run` lists each drive that ran code outside its DOS ROM as `driveUNIT`, its RAM at the run's end with its `Facts.drives` as the oracle) |
| P10 | Tape: TAP reader, datasette device, loader-family identification | vagrant-moses, app | partly done (vagrant-moses 0.45.0 `tape`, `insert_tape`: `debug game.tap` boots with the tape in the datasette, `tape play\|stop\|rewind`, `--keys` types `LOAD`; 0.46.0 `media.iter_prgs` lists a TAP's KERNAL files: `dis game.tap` lists one, `--file` picks among several); runs done (awhbitahl 0.8.8 `tape=`, `tape_play=`: `--run`, `--stages`, `where`, `who-writes`, `why`, `ask` and `sidtrace` take the tape whole in the datasette from `READY`, PLAY at frame 100, `LOAD` and `RUN` typed unless `--keys` types; `--file` picks a KERNAL file to run as a PRG); a run's copies done (awhbitahl 0.8.10: the KERNAL loader's stores from `$BD` and `$A4` are not copies, so `--run` places the loaded program's own copies, `loaded at`); loader-family identification open |
| P11 | VSF chip state on resume | vagrant-moses, awhbitahl | done (awhbitahl 0.8.0 `chips=` on `freerun.resume`, `states`, `stages` and `who_writes`; vagrant-moses `vsf.machine` for `debug`): an x64sc snapshot resumes its CIAs, VIC-II, SIDs and REU, PAL or NTSC |
| P12 | Inputs: joystick, RESTORE, timed key and joystick scripts (`--keys`, `--joy`) | vagrant-moses, awhbitahl, app | done (awhbitahl 0.8.2 `inputs=` on `freerun`'s runs, vagrant-moses `inputs` and `Machine.schedule_inputs`: `--keys`, `--joy` and `--restore` on `--run`, `--stages`, `where`, `who-writes` and `debug`) |
| P13 | CRT cartridges and freezer behaviour | vagrant-moses, app | partly done (vagrant-moses 0.45.0 `cartridge`, `attach_cartridge`, `Stop.bank`: static banks as address spaces, `info` type, mode and banks; `debug cart.crt` attached and reset, `cart`, `freeze`, stops with their bank, reverse steps across bank switches); runs done (awhbitahl 0.8.8 `cartridge=`: `--run`, `--stages`, `where`, `who-writes`, `why`, `ask` and `sidtrace` attached from the reset, each bank listed with its run facts, see D2); freezer behaviour in runs open |
| P14 | Value search and diff over time; who writes this | awhbitahl, vagrant-moses | done (awhbitahl 0.8.0 `freerun.where` over `states`, `freerun.who_writes`: `where`, `who-writes`) |
| P15 | Packer, cruncher and loader identification; exomizer through pydexomizer | app | open |
| P16 | Raster line and cycle of I/O accesses and interrupt entries | vagrant-moses `beam`, awhbitahl | done (awhbitahl 0.8.0 `Facts.entry_beams` and 0.8.2 `Facts.io_beams` as dejennings 0.3.5 `FrontEnd.notes`: a comment on the handler's row and its `info` entry line, and one per I/O register and access kind on the accessing instruction's row) |
| P17 | `--run` descent cost | dejennings, cloudchaymber | done with D1 (P3 removed the ROM part) |
| P18 | A picture: VIC rendering | vagrant-moses, or VICE through G5 | open |
| P19 | Game layouts without certified play: presentation extents from observed accesses | darc-cyty | open |
