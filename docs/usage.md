# Usage

`jennings-handler COMMAND IMAGE [options]` runs a dejennings command on any input. The commands
are `dis`, `xref`, `find`, `info`, `hex` and `trace`, with every dejennings option (dejennings
docs/api.md, *CLI*). `jennings-handler COMMAND --help` lists both option sets. `debug`
([below](#debug)), `serve` ([serving the machine](#serving-the-machine)), `where` and
`who-writes` ([queries](#queries-over-the-run)) and `tracks` ([track map](#track-map)) are the
app's own commands.

## Identify players and packed programs

```sh
jennings-handler info tune.sid --identify --json
jennings-handler info game.d64 --file GAME --identify
jennings-handler dis game.prg --identify
```

Use `--identify` on a static listing or summary. It examines the selected file before
overlays. Text summaries list candidates or report `unknown`. JSON places all candidates
in `header.identification`, an empty list when nothing matches. A listing annotates the
row at each matching address when present. Multiple matches remain separate.

- For a PSID or RSID, install `jennings-handler[sid]`. pysidtracker's SIDId signatures
  apply to the loaded payload, excluding the file header. Each matching player gets its
  first matching signature number, address and length in bytes.
- For a PRG, pydexomizer checks Exomizer `mem` streams in both directions with the default
  protocol `-P39`. The end marker must consume the final stream byte. For `sfx basic`,
  the SYS target must contain the stack-copy loop and bounded emulation must extract
  data. JSON reports the variant, evidence, address, output start and output length.
  SFX rows describe disjoint written regions outside the low-memory loader workspace.
  See [recovery](recovery.md#exomizer) for the replay limits.
  Custom stubs and other protocols can go unrecognized.
- [Unpack](recovery.md) decodes Pucrunch streams and recognizes C64
  self-extractors from Pucrunch, ByteBoozer 2 and TSCrunch. Supply an
  explicit format to recover Doynamite or other headerless streams.

## Inputs

| Input | Read by | Entries and banks |
|---|---|---|
| `.sid` (PSID/RSID, v1-v5) | pypsid `SidFile` | init (the load address when 0) and play (when not 0). With the `[sid]` extra, each `JMP` of the slot table at the load address is a `slot` entry (pysidtracker `slots.add_slots`). A PSID takes the `$01` sidplayfp's driver banks in at each address (vagrant-moses `c64.psid_iomap`). An RSID takes `$37`, its slots too. An RSID at `$0801` without init is a BASIC program entered at its `SYS` line |
| PRG, VICE snapshot (`.vsf`), 64 KiB dump, `PATH@ADDR` | dejennings `load` | the BASIC `SYS` target, or the snapshot's PC |
| zip, gzip, D64/D71/D81, T64, PC64 `.p00`, nested in any order | vagrant-moses `media.iter_prgs` | those of the file inside |
| G64, G71, NIB, NBZ, P64 | vagrant-moses `images.disks.load`, its files by `media.iter_prgs` of that `Disk` | those of the file inside |
| Flux: SCP; a KryoFlux stream set as a directory, one of its `trackNN.S.raw` files (the set sharing its name prefix) or a zip | vagrant-moses `images.disks.load` (each track's best revolution), its files by `media.iter_prgs` of that `Disk` | those of the file inside, as `SET/FILE` (`dump/track/GAME`) |
| IMD (ImageDisk, 250 kbps MFM) | vagrant-moses `images.disks.load` (an `MfmDisk`), its files by `media.iter_prgs` | those of the file inside |
| `.crt` (bare, or in zip/gzip) | vagrant-moses `cartridge.read_crt` | bank 0's ROML/ROMH as the `c64` image; each other bank its own listing, `romlN`/`romhN`, at the chip's load address (ROMH at `$E000` when the header sets Ultimax). Entries: the CBM80 cold (`reset`) and warm (`nmi`) starts at `$8000`, or in Ultimax the `$FFFA`-`$FFFF` vectors |
| `.tap` (v0-v2, bare, or in zip/gzip) | vagrant-moses `media.iter_prgs` (its standard KERNAL files, `TAPE/NAME`); `debug`, `serve` and every run (`--run`, the queries, `ask`, `sidtrace`) take the tape whole (`tape.parse_tap`) | those of the file inside |

A disk image is decoded once (vagrant-moses `images.disks.load`): its files are listed from that
`Disk` and a file from it keeps the `Disk` for the drive its runs put it in (*Drives on the
serial bus*). A malformed or truncated dump is a load error. A TAP's files are its readable
KERNAL programs; a tape whose programs are turbo-loaded or unreadable holds none.

`info` on a `.crt` starts with its type, mode and banks:

```
cartridge magic_desk (type 19) 'SWITCH'
mode      8k (EXROM low, GAME high)
bank      roml0  $8000-$9FFF  start
bank      roml1  $8000-$9FFF
; ==== c64 (c64) ====
file      crt SWITCH
...
```

`dis`, `xref` and `info` list each bank under its own heading (`; ==== roml1 (c64) ====`); `hex`
and `find` read bank 0. `--run`, `--stages`, `where`, `who-writes`, `why`, `ask` and `sidtrace`
run a `.crt` attached from its reset and a `.tap` whole in the datasette (*Cartridges and tapes*
under `--run`). A run picks a file from a `.tap` only with `--file NAME`: the file is a PRG and
runs as one, without its tape. A cartridge of a hardware type vagrant-moses does not run
(`info` says `not run by vagrant-moses`) is an error for a run.

The header fields of a `.sid` go to `info`. They are the name, author, released, load, init,
play, songs, start song, version, clock, SID addresses and SID models.

`--file NAME` picks the file inside a container. NAME can be the file's path in the container,
its name, or a shell pattern of either. A container holding one file needs no `--file`. With
`--base` or `--kind`, the bytes are read as given and containers are not opened.

## `--run`

`--run` runs the program free on a booted C64 (vagrant-moses' machine with the real ROMs,
interrupts and I/O), observed by vagrant-moses' `freerun`, before disassembling it:

- **A `.sid`:** for each song (`--song N`, repeatable; default every song), init is called
  with the zero-based song number under the `$01` of its entry. The observation budget is
  `--frames N` video frames (default 3000), including init. A PSID runs with VIC and CIA
  interrupts masked. The header's speed bit selects each song's play clock. Video songs
  call play once per frame. CIA songs use CIA1 timer A's latch plus one cycle, sampled at
  each play entry so that timer changes during playback affect later intervals. An RSID
  runs its own interrupts.
- **A PRG:** from its BASIC `SYS` target, or an `--entry`, for `--frames` frames.
- **A VICE snapshot:** resumed with its registers and `$00`/`$01`, for `--frames` frames. An
  x64sc snapshot (a `C64SC` one with a `VIC-II` module) also resumes its CIAs, VIC-II, SIDs and
  REU as the snapshot holds them, PAL or NTSC as its VIC-II is (vagrant-moses `freerun.resume`,
  `states` and `stages` with `chips=`, vagrant-moses `vsf.machine`). Any other snapshot resumes
  on a booted C64 with its RAM and registers, and stderr says so:
  `the snapshot has no x64sc chip state: resumed on a booted C64 with its RAM and registers`.

- **A `.crt`:** attached and the C64 reset with it mapped (vagrant-moses `freerun` with
  `cartridge=`), for `--frames` frames from the reset vector's first instruction.
- **A `.tap`:** in the datasette of a C64 booted to `READY` (`tape=`), PLAY pressed at frame 100
  (`tape_play`), for `--frames` frames from `READY`. Unless `--keys` types something, the run
  types `LOAD`, RETURN, `RUN`, RETURN from frame 0 (`0:LOAD\rRUN\r`): the `RUN` waits in the
  keyboard buffer until the load ends, so a KERNAL tape loads and runs in about 1000 frames.
  `--keys` replaces those keys; `--joy` and `--restore` add to them.

The run needs the C64 ROMs (vagrant-moses `roms`); without them `--run` fails with the reason.
The observed facts (executed starts, transfers, opcodes fetched at each start, the addresses
each instruction read or stored, and interrupt entries) are dejennings' oracle. Each interrupt
entry is named `irq` or `nmi` from the run's entry events (deity-informant-evidence `Facts.entries`, as
`Oracle.entry_kinds`), labelled `IRQ_XXXX` or `NMI_XXXX` in every listing and every stage. The
handler's row (`dis`, `--source`) and its `info` entry line carry a comment with the raster line
and line cycle of each beam position the CPU began entering it at (`Facts.entry_beams`; the
first eight, then how many more). Each instruction that read or wrote a chip in
`$D000-$DFFF` carries one comment per register and kind, with the beam positions of those
accesses (`Facts.io_beams`, also the first eight). `info --json` has every note under `notes`:

```
085E  48        IRQ_085E:PHA  ; line 48 cycle 7, line 48 cycle 8, line 302 cycle 45
086E  0E 19 D0  ASL VIC_VICIRQ  ; read $D019 at line 48 cycle 39, ...; write $D019 at line 48 cycle 41, ...
entry     $08CE  nmi  ; line 1 cycle 43, line 7 cycle 10, ... line 40 cycle 1 and 11 more
```

For programs without SID play, `--run` labels data rows in the C64 listing
`observed data`. A row joins consecutive bytes touched by the same read or
write site, including overlapping sweeps. Instruction bytes, the stack and volatile
ranges are excluded. Copy destinations get data rows only for observed video
roles. The end listing uses the latest generation at each site.
With `--stages` each stage has its own rows. These rows describe access coverage
during this run. They give no guarantee about the full size of a table.

For a `.sid` with a play address, each selected song starts from its own
copy of a booted C64. Init runs with the registers the PSID driver enters it with, the
song index in A, and the header's clock and SID configuration. Raster waits and SID reads use the running
chips. The proof, listing and reducer share this initialization. The start
state records RAM, the processor port direction and play mapping, init
stores and the ordered I/O log.

Play certification covers every call, or the first N calls for songs with
a specified count. The command prints each song's scope to stderr.
A flat certificate is used only when its accesses and instruction fetches
allow it. Calls touching the CPU port or reading the BASIC or KERNAL
windows, including RAM under ROM, use deity-informant-evidence's banked orbit. It takes
the play entry mapping and tracks port changes across calls. Mapped I/O
is output-only on this route. A read of a mapped device prevents a banked
certificate. The listing reports certification failures on stderr.

deity-informant-memory builds the layout from the certified accesses. The flat route
can also recover table strides and split words from per-operand facts.
Banked certificates retain instruction bytes, operand values and indexed
bases by mapping, site, direction and slot. `why cell:A000` groups bus
values by backing store and origin, including verified synthetic reads.
`why cell:A000@1010` replays the certified song calls to sample the visible
byte just before $1010. Device reads are unavailable. `why end:2000` gives
the observed exclusive end of each mapped indexed run containing $2000.
Only contiguous indexed RAM data can supply flat listing rows.

An indirect JMP also selects mapped certification. `why pc:1010` reports
the pointer and destination as a pair for each mapping and origin. A byte
query for either vector byte shows the same evidence, including a vector
whose high byte wraps to the beginning of its page. Static descent follows
nested helpers that read a caller's inline payload through a shared
pointer when their logical return frames and continuations are unambiguous.

For banked play, `--synth` and `@synthetic` use branch conditions to select
single or joint changes to RAM read by play. Init stores, play stores, code, the stack and
CPU port cannot supply edits. Every witness must take the requested side
in a mapped call and agree with independent C64 replay on instruction
bytes, mappings, edges, operand slots, addresses, values and indexed bases. A repeated read of one byte
shares one edit across dependent conditions. An unreachable side requires
a separate flag-range proof over an immutable control graph. A side with
neither a witness nor a proof remains open. `why side:1004-1007` gives
the deciding flag or the reason the side is open. To compare the full play prefix as well, run
`python tools/check_banked.py --songlengths FILE TUNE.sid` or supply
`--calls N` for a fixed prefix. With `--save-witnesses FILE` the check
writes verified branch sides and entry RAM digests keyed by tune digest,
song and call count. A subsequent `--require-witnesses FILE` requires each
saved case and witness to reappear and pass replay.

`--run` cannot be combined with `--facts`.

For a program that is not a `.sid`, `--run` also takes the run's end state (deity-informant-evidence
`freerun.stages(..., end=True)`, the `RunState` at its end, from the stages' own replay): the end state's RAM becomes the image's
memory, its segments and entries kept, so code the run copied, decrypted or unpacked is listed
decoded at its run address. Its oracle is the run's stages (vagrant-moses `freerun.stages`, as
`--stages` cuts them) through dejennings `end_facts`: each address is decoded with the facts of
the last stage that executed it, so an earlier generation's opcodes at that address are left
out (dejennings docs/rules.md, *Stages*). One line on stderr reports the end state:

```
run ended at $C022, cycle 393120: A=$1B X=$2E Y=$0A SP=$EE P=$35 $00=$2F $01=$37, raster line 300 cycle 55
run CPU jammed at $0812, cycle 20: A=$01 X=$00 Y=$0A SP=$F1 P=$30 $00=$2F $01=$37, raster line 301 cycle 12
```

A CPU that stops at a `JAM` ends the run there, reported with its PC.

The blocks the run's CPU copied unchanged (deity-informant-evidence `Facts.copies`: a load and a store of the
same byte, not transformed between them) are given to dejennings as `--copy` would give them
(`FrontEnd.copies`): a copied block whose source is in the load image and whose run address no
other span or copy takes is listed at its run address, each row's comment naming where it was
loaded. A copy into the RAM under I/O is one like any other; a destination copied from several
sources gets one copy per source, and dejennings places none of those that overlap. A copy
from outside the load image (a ROM, or bytes the run made) is not placed. When the run made
more copies in a frame than deity-informant-evidence keeps, stderr says how many it dropped.

```
0400  EE 20 D0  D0400: INC VIC_EXTCOL  ; loaded at $0866; read $D020 at line 303 cycle 20; ...
D000  A9 02     DD000: LDA #$02  ; loaded at $086F
```

Use [`--extract DIR`](extract.md) with `dis --run --stages` to save each cut’s RAM, mappings and execution facts.

`--stages` (with `--run`, on a program that is not a `.sid`) lists the run by generation
instead: vagrant-moses `freerun.stages` cuts the run at each first execution of a byte it wrote,
and dejennings lists each stage under a `; ==== stageN (c64) ====` heading from its memory at
the cut and its own facts (dejennings `sections.listings(stages=...)`; docs/rules.md,
*Stages*). Stage 0 is the load image from the run's entry; each later stage's cut PC is a
`STAGE` entry and its spans add the bytes earlier stages wrote. `dis`, `xref` and `info` list
every stage; the end state is still reported on stderr. Every stage is given the copies of the
whole run (each stage's `Facts.copies` joined), so a stage lists a copied block at its run
address where that stage's spans leave it free: stage 0 shows where each block goes, and a
later stage whose spans hold bytes earlier stages wrote there lists those bytes instead.

```
jennings-handler dis cracked.prg --run --frames 100 --stages
```

`--songlengths FILE` (with `--run` on a `.sid`, and the `[sid]` extra) gives each wanted song
the duration listed under the file's MD5 in HVSC `Songlengths.md5`. Observation rounds
that duration up to whole video frames using the tune's PAL or NTSC clock and cycles per
frame. Certification uses the play-call count from pysidtracker `songlength.song_calls`.
A multi-speed tune can make several calls per video frame. Unlisted songs use `--frames`
for observation and unlimited certification. `why` and `ask` use the same two budgets.
`run.documented(img, path, songs, fallback)` returns the two mappings, observation frames
first and certification calls second. `run.documented_calls` returns only the call counts.

### Workers

`--workers N` (default 1) certifies play's distinct song start states in up to N threads at once
(deity-informant-evidence `runfacts.certify(..., workers=N)`), each holding its own observation and proof
state, so N bounds both the threads and the memory they take. `--workers auto` is the number of
CPUs the process may run on (`os.sched_getaffinity`). The output is the same for every N: the
states keep their order and songs with the same start state and call count share one task. It
applies wherever play is certified: `--run` on a `.sid` (with or without `--songlengths`,
`--synth` and `--save`), `why` on a `.sid` and `ask`. `why` on a saved run, `why ... repeat` and
`reduce` certify nothing; `reduce` passes `--workers` on through its `--test` command. A value
that is not a positive integer or `auto` is a usage error (exit status 2), and `--workers`
other than 1 without `--run` is an error like `--songlengths` without it.

```
jennings-handler dis tune.sid --run --songlengths Songlengths.md5 --workers 4
jennings-handler why tune.sid 1023 --workers auto
```

See [analysis](analysis.md) for `why`, `--synth`, `--save`, `diff` and `sidtrace`, and
[ask and reduce](ask-reduce.md) for predicates and reduction.

### Cartridges and tapes

A cartridge's run lists bank 0 as the `c64` listing and each other bank as its own `romlN` or
`romhN` listing, each with its own run facts. deity-informant-evidence keeps the cartridge mappings each start
ran under (`Facts.banks`: the CPU port, EXROM and GAME, cartridge RAM and the bank;
vagrant-moses `cartridge.mapping`), and the edges, opcodes and data accesses of each start per
mapping (`Facts.bank_edges`, `bank_fetches`, `bank_accesses`). The app reads which chip the CPU
fetched each start from under each mapping as the C64's PLA maps it (ROML at `$8000` with LORAM
and HIRAM set in 8K and 16K modes, ROMH at `$A000` with HIRAM in 16K, both always in Ultimax
with ROMH at `$E000`; cartridge RAM over ROML is neither). A start run from a bank but 0 goes to
that bank's listing, and every other start to the `c64` listing, whose memory is the run's end
state (or each stage's, with `--stages`) with bank 0's chips over their windows. Each listing
takes only the edges, fetches, beam positions and accesses its own mappings made, so a start run from several
banks is in each of their listings with what it did there. An edge that switches the bank is
the listing's it leaves: `STA $DE00` at `$800B` in bank 0, landing on `$800E` in bank 1, is a
`$800B -> $800E` edge of the `c64` listing alone. A bank the run never executed is listed from
its entries alone.

```
$ jennings-handler dis --run --frames 20 switch.crt 8009-8014
run ended at $800B, cycle 393120: A=$00 X=$00 Y=$00 SP=$FF P=$37 $00=$2F $01=$37, raster line 87 cycle 15
; ==== c64 (c64) ====
8009  A9 01     RESET: LDA #$01
800B  8D 00 DE         STA $DE00  ; write $DE00 at line 0 cycle 0, ...
800E  EE 20 D0         INC VIC_EXTCOL  ; read $D020 at line 0 cycle 1, ...
8011  4C 09 80         JMP RESET
; ==== roml1 (c64) ====
8009  A9 00     RESET: LDA #$00
800B  8D 00 DE         STA $DE00  ; write $DE00 at line 0 cycle 0, ...
...
```

A tape's run lists its end state's whole RAM, so the program the tape loaded is listed where it
ran, and its copies are placed (`loaded at`). deity-informant-evidence leaves out the KERNAL loader's stores of
each byte from its tape and serial receive buffers (`$BD`, `$A4`) while the KERNAL is mapped, so
the copies are those the code made once running. The copies the KERNAL and BASIC ROMs made
while mapped, their work-area copies from typing `LOAD` and `RUN` among them, are left out by
each copy's storing instruction and mapping (deity-informant-evidence `Facts.copy_pcs`), for every run.

```
$ jennings-handler dis --run --frames 1000 game.tap 0801-0811
run ended at $E5CF, cycle 19656000: A=$00 X=$00 Y=$0A SP=$F2 P=$32 $00=$2F $01=$27, raster line 300 cycle 55
080D  EE 20 D0         INC VIC_EXTCOL  ; read $D020 at line 222 cycle 17; write $D020 at line 222 cycle 19
0810  60               RTS  ; -> $E147
$ jennings-handler dis --run --frames 1500 copy.tap c000-c00f
run ended at $E5CF, cycle 29484002: A=$00 X=$00 Y=$0A SP=$F2 P=$32 $00=$2F $01=$27, raster line 300 cycle 57
C000  40 41 42 43 44 45 46 47 48 49 4A 4B 4C 4D 4E 4F  DC000: .byte $40,$41,$42,$43,$44,$45,$46,$47,$48,$49,$4A,$4B,$4C,$4D,$4E,$4F  ; loaded at $0900; "@ABCDEFGHIJKLMNO"
```

### Inputs to the run

`--run`, `--stages`, `where`, `who-writes` and `debug` take inputs, each repeatable, timed in
frames from the run's start (for a `.sid`, each song's start; for `debug`, the session's
start), a frame as long as the image's clock makes it (vagrant-moses `freerun.frame_cycles`):

| Option | Input |
|---|---|
| `--keys FRAME:TEXT` | TEXT typed as PETSCII from FRAME, each key held 3 frames and 3 frames apart, SHIFT as a code needs it; `\r` or `{return}` is RETURN (vagrant-moses `inputs.petscii`, `key_events`) |
| `--joy FRAME:PORT:DIRS` | joystick PORT (1 or 2) holds DIRS, a comma list of `up`, `down`, `left`, `right` and `fire`, from FRAME on; an empty list releases it |
| `--restore FRAME` | RESTORE pressed at FRAME and released a frame later |
| `--freeze FRAME` | the cartridge's freeze button pressed at FRAME (vagrant-moses `(frame, "freeze")`); a run of anything but a cartridge refuses it |

```
jennings-handler who-writes game.prg c000 --keys '50:RUN\r' --joy 200:2:up,fire --joy 210:2:
jennings-handler debug game.prg --restore 100 --do "break fe43; run"
jennings-handler dis --run --frames 20 freezer.crt --freeze 10
```

They are vagrant-moses input events (`inputs.normalise`) given to deity-informant-evidence's runs
(`inputs=`) and, in `debug`, scheduled on the machine (`Machine.schedule_inputs`). A malformed
option, or an input the library refuses, is an error; without `--run`, `dis`, `xref` and `info`
refuse them.

### Drives on the serial bus

`--run`, `--stages`, `where`, `who-writes` and `debug` run with disk drives on the serial bus. A
program from a disk image has that disk in drive 8, of the model the image is made for
(`images.disks.DRIVE_MODELS`): a 1571 for a D71 or G71, a 1581 for a D81 or IMD, else a 1541
(SCP and KryoFlux dumps included). Without a drive on a unit, the KERNAL's serial
routines find no device there (ST `$80`).

| Option | Drive |
|---|---|
| `--drive UNIT:MODEL[:IMAGE]` | a MODEL (`1541`, `1571` or `1581`) drive as UNIT (8 to 11), the disk image IMAGE in it (any input table disk image or dump, a KryoFlux directory or stream file too; a D81 or IMD for a 1581), else empty; a drive 8 replaces the disk image's own (repeatable) |
| `--no-drive` | no drive 8 with the disk image the program was loaded from |

```
jennings-handler dis game.d64 --run --no-drive                       # as if no drive answered
jennings-handler who-writes game.prg c100 --drive 8:1541:data.d64 --drive 9:1571
```

They are `drives=` on vagrant-moses' `freerun` runs and, in `debug`, attached to the machine before its
first checkpoint (vagrant-moses `peripherals.attach`, `Machine.attach_drive`). The DOS
ROMs come from vagrant-moses `roms.drive_rom`. A malformed option is an error; a drive the
library refuses (a unit attached twice, a disk of the wrong kind for its model) is an error of
the run or the session; without `--run`, `dis`, `xref` and `info` refuse both options.

What each drive's CPU ran over the run, code a program uploads with `M-W` and runs with `M-E`
included, is in `run.observe(...).drives[UNIT]` (deity-informant-evidence `Facts.drives`, in the drive's own
address space). With `--run`, `dis`, `xref` and `info` list each drive that ran code outside
its DOS ROM in its own address space, under `; ==== driveUNIT (MODEL) ====` after the C64's
listing (or its stages): the drive's RAM at the run's end (vagrant-moses `RunState.drives`) from
`$0000` with what the drive ran as the oracle, its I/O registers and job queue named. With
`--stages` it is listed once, from the end of the run. A `.sid`'s drives are listed from each
song's end, as `driveUNIT.songN` when several songs run. `--roms` adds the DOS ROM code the drive
ran as `driveUNIT.rom`. A drive that ran only its DOS is not listed.

```
jennings-handler dis loader.d64 500-506 --run
; ==== c64 (c64) ====
; ==== drive8 (1541) ====
0500  A9 5A            LDA #$5A
0502  8D 10 05         STA D0510
0505  60               RTS  ; -> $EBFF
```

## Queries over the run

Use [control flow queries](analysis.md#control-flow) to explain conditional branches and indirect jumps.

`where` and `who-writes` run a program that is not a `.sid` as `--run` does (a snapshot with its
chip state, a cartridge from its reset and a tape from `READY` too; `--entry` is an error for a
cartridge or a tape) and query the run at its cuts. A cut is `end` (the end of the run, or where the
CPU jammed), `unpacked` (the last stage's cut), `pc=ADDR` (the first execution of ADDR),
`cycle=N` (the first instruction from cycle N of the run) or `stage=K` (stage K's cut, as
`--stages` cuts; 0 is the run's start), a number decimal, `0x` or `$` hexadecimal (vagrant-moses
`freerun.cut`). Both take `--file`, `--base`, `--kind`, `--entry ADDR`, `--frames N`
(default 3000), the run's inputs (*Inputs to the run*) and drives (*Drives on the serial bus*).

`jennings-handler where IMAGE VALUE... [--text TEXT] [--at CUT]... [--max N]` searches RAM at
each cut (default `cycle=0` and `end`; vagrant-moses `freerun.states`, then `freerun.where`) for the
value: hex bytes in memory order, or `--text`. Each cut gives one line with its cycle, the pc
about to execute, the number of hits and the first `--max` (default 32) addresses (or `none`),
then what is new and gone since the cut before it:

```
jennings-handler where packed.prg A9 03 --at cycle=0 --at stage=1 --at end
cycle=0      cycle 12 pc $E5CD: none
stage=1      cycle 151 pc $0400: none
end          cycle 393121 pc $0863: 1 at $0875
             new $0875; gone none
```

A cut the run never reaches is `not reached`.

`jennings-handler who-writes IMAGE RANGE [--at CUT] [--log] [--limit N]` names the last writer
of each byte of RANGE (`ADDR`, `LO-HI` or `LO:HI`, hex, inclusive) up to the cut (default `end`;
vagrant-moses `freerun.who_writes`): its pc, the writer's kind (`cpu`, `cpu_port`, ...), the opcode
of a CPU store and the cycle, or that no write changed the byte. `--log` adds every write kept
(the latest `--limit`, default vagrant-moses' `smc.WATCH_LIMIT`), oldest first, and how many
were dropped. The host's own writes are not kept.

```
jennings-handler who-writes cracked.prg 0400-0401 --at stage=1 --log
$0400  by $0816 (cpu, op $9D) at cycle 136
$0401  no write changed it
cycle 122  $0401  $20 -> $20  by $0816 (cpu, op $9D)
cycle 136  $0400  $20 -> $EE  by $0816 (cpu, op $9D)
```

`run.where(img, frames, value, at)` and `run.who_writes(img, frames, lo, hi, at, limit)` give
the same from Python.

## Disk survey

`jennings-handler survey ROOT --out DIR [--limit N] [--workers auto|N]` scans GCR disk
images in a tree, including nested zip files. The first run caches a listing in
`items.json`. Repeat with the same root and output directory to resume from the saved
`part-*.npz` tables, or omit ROOT to report only the completed parts. Use a fresh output
directory to inventory a changed tree. The command prints JSON totals. In
`DIR/summary.json`, `pairs` gives aggregate agreement and `image_pairs` lists the number of
compared tracks and their mean agreement per matched NIB-family and G64 image.

## Track map

`jennings-handler tracks IMAGE --compare OTHER` maps IMAGE with matching tracks from OTHER
as additional revolutions. Both images must use the same recording family. Missing and
extra keys refer to GCR halftrack keys or MFM cylinder/head pairs. A 1581 Read Track
capture archive (`.npz`) or directory also works as either input.

`--json` includes each track's revolution count. GCR DISAGREE regions give the covered
reference byte range in `byte_start` and `byte_end`, relative to the map's bit origin.
For multi-revolution MFM tracks, `disagreements` identifies sectors by C/H/R and copy,
and `weak_bytes` gives the revolution and payload byte ranges differing from the per-byte
mode. The first read breaks ties. Offsets and revolution numbers start at zero, and ends
are exclusive.


`jennings-handler tracks IMAGE [--file NAME] [--all] [--json]` maps the tracks of a GCR disk
image (D64, D71, G64, G71, NIB, NBZ, P64, SCP or a KryoFlux stream set: a directory, a stream
file or a zip) or a 1581 MFM one (D81, IMD), or the one inside a container (`--file` picks among
several). It is vagrant-moses
`images.diskmap.disk_map` over the image's captures (`images.image`), judged against the
clean-DOS bounds the library ships. Each track gets a kind:

| Kind | Track |
|---|---|
| `standard` | nothing differs from a DOS-formatted track |
| `killer` | one sync covers the whole revolution |
| `unformatted` | no header, or no sync |
| `weak` | weak or no-flux regions, revolutions that disagree, capture faults, unstable regions |
| `non-standard` | any other region off clean DOS (syncs, gaps, headers, data, density), or sector errors |
| `empty` | a halftrack or a track past DOS's that holds nothing |

The text map summarises the standard and empty tracks on its first line, then gives a row per
other track (every track with `--all`): its density zone (`!` when not DOS's), the sectors found
of DOS's count, the DOS errors (`23:1`, error 23 once), its syncs and its anomalies per class,
then one line per region kind with its first bit span, count and stability across revolutions:

```
jennings-handler tracks game.scp
game.scp: 35 tracks, 33 standard (1-19, 21-34)
TRACK  KIND         ZONE  SECTORS  SYNCS ERRORS         ANOMALIES
20     non-standard 2     19/19    38    23:1           data 1
       DATA_CHECKSUM  bits 15231-17831, unconfirmed
35     killer       0     0/17     1     -              sync 1
       KILLER         whole track, unconfirmed
```

`--json` gives every track: `track` (`17.5` a halftrack), `side`, `kind`, `bits`, `zone`,
`std_zone`, `sectors`, `expected`, `errors` (`{DOS error: count}`), `syncs`, `sync_max`,
`anomalies` (`{class: regions}`) and `regions` (`kind`, `class`, `rev`, `start`, `end` bits,
`detail`, `stability`). A progress bar goes to stderr when it is a terminal.

A 1581 disk (D81, IMD) has a row per cylinder and physical head, both from 0, named
`CYLINDER` or `CYLINDER/1` (the head; a 1581 sector ID's side is `1 - head`). Its rows give the
IMD mode instead of the zone, the readable sectors of the 10 DOS lays out, and its errors by
name (`bad_id`, `bad_data` CRC failures, `rnf` sectors not found) instead of syncs and DOS
codes; `--json` has `mode`, `sectors`, `expected`, `errors` and `layout` (`missing`, `extra`,
`deleted`, `odd_size`, `odd_gap`, `interleave`) for each:

```
jennings-handler tracks game.imd
game.imd: 160 tracks, 158 standard (0-4/1, 5/1-9/1, 10/1-79/1)
TRACK  KIND         MODE  SECTORS  ERRORS               ANOMALIES
5      non-standard 5     9/10     bad_data:1           data 1
       DATA_CHECKSUM  bits 15344-19464, unconfirmed
10     non-standard 5     9/10     rnf:1                header 1
       ID_MISSING     whole track, unconfirmed
```

## Coverage listings

`jennings_handler.listing.Listing.disassemble(mem, entries, cov=None, ranges=(), resolve=False,
tables=(), names=None, inside=None)` writes a 6502 listing with a `.jcov` sidecar for
deity-informant-evidence's coverage.py plugin (deity-informant-evidence docs/coverage.md, *Reporting*):

```python
from jennings_handler.listing import Listing
from deity_informant_evidence.coverage.report import write_data

listing = Listing.disassemble(mpu.memory, [0x0800], mpu.cov, ranges=[(0x0800, 0x0FFF)])
listing.write("prog.s")                       # prog.s + prog.s.jcov
write_data(mpu.cov, "prog.s")                 # .coverage-6502
```

It is dejennings' recursive descent (`dejennings.descend`) rendered by `dejennings.text`, with
the sidecar built from its rows. `listing.descended` gives the dejennings `Listing` itself.

- Descent starts from the entry points, every executed address, and the targets of
  `cov.edges` and `cov.entries`, so code reached only through `JMP (ind)` or RTS dispatch is
  listed. The coverage map is the descent's oracle (`listing.oracle`): executed starts, dynamic
  edges, interrupt entries, and the bytes read and written. `listing.facts_oracle` is the oracle
  of deity-informant-evidence's observed `trace.Facts`.
- `run.image_oracle(img, facts)` is the oracle to keep beside an image and list it from without
  the run: the starts that ran from RAM with the opcode `img` holds, their interrupt entries and
  accesses, the opcodes of the starts that ran several, and only the edges decoding `img` does
  not show. `img` holds a copied block at its run address too (`img.place`).
- Every entry is taken with all RAM (`$01` = `$30`), as the coverage CPU sees memory.
- A branch side dejennings proves unreachable (deity-informant-analysis) is left out of the arcs.
- Executed instruction starts are always listed, even when they overlap. Statically found
  starts that overlap listed bytes are dropped.
- Bytes inside `ranges` that no instruction covers become non-executable `.byte` rows.
- `names={address: name}` override dejennings' labels. `inside=[(lo, hi)]` limits static
  descent to instructions wholly inside those inclusive spans.
- `resolve=True` also decodes code reached only through table entries a run never took
  (dejennings' resolution on `deity-informant-analysis.vsa.resolve`); `listing.resolved` holds those
  `[[transfer, target]]`. It is opt-in because an unbounded index can find a valid-looking
  target in data the run never touched.
- `tables=[(lo, hi, n, stride, high)]` decodes from the words of each split table and keeps its
  bytes as data (`deity-informant-analysis.vsa.resolve.split_table`).

`python -m jennings_handler.sites STATE --pc ENTRY ADDR... [--calls N] [--around BYTES]` lists,
for a RAM dump, the instructions of an entry's calls that load or store each address (deity-informant-evidence
length mode, `runfacts.certify(..., calls=N)`), each disassembled with the bytes after it.

## `debug`

`jennings-handler debug IMAGE [options] --do "CMDS"` (or `--script FILE`; commands from stdin
without either) runs a debugger session (`jennings_handler.session.Session`) on any input the
app loads:

```
jennings-handler debug game.prg --do "break 0810; run; regs; mem 0400 16; back; step 3; who d020; profile"
```

The program is placed in a C64 booted with the real ROMs (vagrant-moses `kernal.boot`; a PRG
with a `SYS` line as BASIC's `LOAD` leaves it, `kernal.load_prg`) and entered as `--run` enters it: a PRG at its
`SYS` target with a return to BASIC's idle loop pushed, a snapshot with its RAM, registers and
`$00`/`$01` (an x64sc snapshot with its chip state, vagrant-moses `vsf.machine`, instead of
booting), a `.sid` at init with A the song (`--song N`) under its `$01`. `--stub` uses
vagrant-moses' ROM-less KERNAL stub instead (no boot). Options: `--file`, `--base`, `--kind`,
`--entry ADDR`, `--frames N` (the most `run`, `next`, `finish` and `until` run; default 100),
`--interval CYCLES` (between checkpoints; default a frame), the run's inputs from the
session's start (*Inputs to the run*) and its drives (*Drives on the serial bus*).

A `.crt` is attached (vagrant-moses `Machine.attach_cartridge`) and the C64 reset: the session
starts at the reset vector's first instruction, so `run` boots into the cartridge. A `.tap` is
inserted in the datasette of a C64 booted to `READY` (`insert_tape`), its keys up; `--keys`
types the `LOAD`, then `tape play` starts it (`--file NAME` picks a `.tap` inside a container,
taken whole). Neither takes `--entry` or `--stub`.

Commands are separated by `;` or new lines; `#` starts a comment. Addresses are hex; counts are
decimal, `Nf` is N frames. A script stops at its first error.

| Command | Does |
|---|---|
| `cpu [c64\|UNIT]` | the CPU the commands below act on: the C64's (the default) or drive UNIT's; without an argument, the current one and the drives attached |
| `break ADDR [if EXPR]`, `delete [ADDR]` | stop before executing ADDR when EXPR holds |
| `watch LO[-HI] [r\|w\|rw] [if EXPR]` (`w`), `unwatch` | stop after an instruction reading (`r`), writing (`w`, the default) or either (`rw`) LO..HI; EXPR also reads `value`, `old`, `addr`, `wpc` |
| `breaks` | list them, every CPU's |
| `run [N]` (`c`) | run the whole machine until any CPU's stop, at most N |
| `step [N]` (`s`), `next [N]` (`n`), `finish` (`out`), `until ADDR` (`to`) | step into, over a `JSR`, out (until the stack rises above its height now), run to |
| `back [N]`, `seek CYCLE` | undo N instructions (to the start when fewer ran); go to the first instruction at or after CYCLE |
| `regs` (`r`), `beam` | registers, `$00`/`$01`, cycle and beam (frame, line, line cycle) |
| `mem ADDR [N] [cpu\|ram\|rom\|io]` (`m`) | memory as the CPU sees it under `$01`, RAM, ROM or the I/O chips (`--` where a view has no side-effect-free byte, as the SID) |
| `dis [ADDR] [N]` (`d`) | dejennings `insn_text` over the CPU's view |
| `live [N\|off]` | show the last N instructions and N starting at pc at each stop, default 8 |
| `label ADDR [NAME]`, `comment ADDR [TEXT]` | name or annotate this mapped address, omitting the name or text to clear it |
| `symbols [FILE]` | list visible user symbols or import ACME, VICE, Kick Assembler or ld65 address labels for this CPU |
| `region [LO-HI TYPE [NAME]]` | list the visible typed regions or declare one, optionally naming its first byte |
| `unregion ADDR` | remove the region containing ADDR and keep its labels |
| `export FILE [vice\|acme\|kickass\|extents]` | export visible labels for `dis --labels FILE` (default VICE) or typed regions for `dis --extents FILE` |
| `save FILE`, `load FILE` | save or replace all labels, comments and typed regions, across CPUs and mappings, as JSON |
| `who ADDR` | the byte's last writer since the start and its latest writes, each with its target (`ram`, `vic`, `sid`, ...) |
| `profile [N]` | run N (default a frame): cycles per routine (`JSR` target or interrupt entry) and per raster line |
| `serve [PORT]` | serve the machine to a VICE binary-monitor client on 127.0.0.1 (port 6502 by default) until it sends QUIT, then return to the prompt (*Serving the machine*) |
| `print EXPR` (`p`) | evaluate |
| `cart` | the cartridge's state (`cart_state()`: bank, mode, EXROM/GAME, enabled, RAM, NMI, the last register writes) |
| `freeze` | press the cartridge's freeze button (Action Replay) |
| `tape [play\|stop\|rewind]` | press a datasette key (`rewind` puts the tape back at its start, keys up); the button, position and length in pulses, and the motor |
| `tape seek PULSE` | position the tape at a zero-based pulse or its end, leaving the button unchanged |

A stop prints its reason (`step`, `interrupt`, `break`, `watch`, `done`, `limit`, `jam`, `back`,
`start`),
the instruction at pc and the registers. A watch stop names the access: `$0401 = $03 (was $02)
by $1203` for a write, `$0400 read $01 by $1200` for a read.

With a cartridge, a stop whose pc lies in its windows, or a watch hit on them, ends with the
bank (`break $8009 (bank 1)`), a watch hit names the chip (`$8008 read $30 roml by $FD07`), and
`mem` and `dis` read the windows as the C64 does. Conditions read `bank` (-1 without a
cartridge): `break 8009 if bank == 1`. The cartridge is in every clone and digest, so `back`
and `seek` across a bank switch restore the bank.

`freeze`, tape keys and `tape seek PULSE` act immediately. Replays from earlier checkpoints
apply them at the start of the corresponding cycle in command order. `back`, `seek` and `who`
retain the history before the controls. Issuing a new control after reversing replaces the
remaining interactive controls from that cycle onward. Scripted inputs stay scheduled.

```
$ jennings-handler debug game.tap --keys '0:LOAD\rRUN\r' --do "run 100f; tape play; watch d020; run 1000f; tape"
> run 100f
limit
  F6FA  60        RTS
...
> tape play
tape play at pulse 0 of 14942, motor off
> watch d020
> run 1000f
watch $D020 = $FF (was $FE) by $080D
  0810  60        RTS
...
> tape
tape play at pulse 14865 of 14942, motor off
```

### Debugging your own machine

A program that drives a vagrant-moses machine can hand it to the debugger where it stands, with
the names, comments and data regions it knows:

```python
from jennings_handler import debug, live
from jennings_handler.session import Session

parser = argparse.ArgumentParser()
debug.console_options(parser)          # --do, --script, --live, --frames, --symbols, --annotations
notes = live.ram_notes({0x1000: "main"}, {0x1000: "frame loop"}, [(0x3000, 0x3020, "words")])
status = debug.console(Session(machine, drives=[(8, "1541")]), parser.parse_args(), notes=notes)
```

`--annotations FILE` replaces `notes`; `notes.save(path)` writes them to such a file.
A `(unit, model)` pair in `drives` is a drive already on the machine. The first checkpoint is where the
machine stands, so `back` and `who` reach no earlier. `dis --annotations` reads the same file.

### Drive CPUs

`cpu UNIT` makes an attached drive's CPU the current one (`cpu 9` with no drive 9 is an error);
`step`, `next`, `finish`, `until`, `back`, `break`, `delete ADDR`, `watch`, `regs`, `mem`,
`dis`, `who` and `print` then act on it, in its own address space, and the interactive prompt
is `(jh 8)` (`(jh c64)` for the C64). `profile` is the C64's only; `run`, `seek` and `beam` are
the machine's. A drive's stops and breakpoints are tagged with it; the C64's are not:

```
$ jennings-handler debug mw.d64 --do "cpu 8; break 0500; run; step; watch 0510; run; back"
> run
break drive 8 $0500
  0500  A9 5A     LDA #$5A
  drive 8 A=45 X=03 Y=00 SP=43 P=..-B..ZC  cycle 2559123
> step
step
  0502  8D 10 05  STA BUF2+$10
  drive 8 A=5A X=03 Y=00 SP=43 P=..-B...C  cycle 2559125
> run
watch drive 8 $0510 = $5A (was $00) ram by $0502
  0505  60        RTS
...
```

A drive's step that enters an interrupt handler stops at the handler's first instruction as
`interrupt drive 8 irq` (or `nmi`, by the vector it landed on): the drive's CPU runs the
interrupt sequence in the step of the instruction before it, so `back` from the handler lands
on that instruction:

```
$ jennings-handler debug mw.d64 --do "cpu 8; break 0500; run; delete; step 1089; step; back"
> step 1089
step
  DAF0  20 02 DB  JSR $DB02
  drive 8 A=FF X=0E Y=00 SP=43 P=..-B...C  cycle 2562766
> step
interrupt drive 8 irq
  FE67  48        PHA
  drive 8 A=FF X=0E Y=00 SP=3E P=..-B.I.C  cycle 2562779
> back
back
  DAF0  20 02 DB  JSR $DB02
  drive 8 A=FF X=0E Y=00 SP=43 P=..-B...C  cycle 2562766
```

A drive's registers line has its own cycle count (its clock, from the machine's cycle 0). Its
`dis` and `regs` name operands by its model's dejennings address space (`VIA1_PB`, `JOB0`,
`BUF2+$10`), as `--space 1541` does, and `mem` names each row's first address the same way. Its
`mem` views are its CPU's (`cpu`) and the parts of it that space calls `ram`, `rom` and `io`.
A watch stop on a drive names the chip the access reached (`ram`, `via1`, `via2`, `cia`, `wd`,
`rom`, `open`). Conditions on a drive's stops read its registers and memory (`cpu()` and the
views); `frame`, `line`, `lc` and `port` are the C64's. `who ADDR` on a drive lists the writes
to its byte since the start (`cycle N  $PC  $00 -> $5A  ram`).

### Linked listings and graphs

```sh
jennings-handler dis game.prg --run --frames 60 --html > game.html
jennings-handler dis game.prg --labels game.dbg --dot calls > calls.dot
jennings-handler dis game.prg --annotations game.json --dot cfg > flow.dot
dot -Tsvg flow.dot -o flow.svg
```

Open the HTML file locally. Select a section and expand Labels. Follow an
operand or a reference to its row and use Back to return. Incoming arrows
identify callers, readers and writers. A green edge marks executed code.
Observed links record transfers and memory accesses from the run.
Each stage or bank has its own address index. With `--save`, the snapshot
still contains the full plain text listing.

The call graph labels each edge with its call site. The instruction graph
includes call targets and continuations. Both omit branch sides proven
unreachable. Supply `--run` to include run evidence in a graph.

### Live disassembly and symbols

See [C64 system symbols](names.md) for built-in debugger names and `--ram-vectors` in listings.

```sh
jennings-handler debug game.prg --symbols game.lbl --live 4 \
  --do "break update; run; comment update frame loop; step; back; save game.json"
jennings-handler debug game.prg --annotations game.json \
  --do "live 4; until update; dis update 8; export game.vs"
```

`live` displays the selected CPU's recent instruction starts (`<`, with cycle)
using the three bytes recorded at each start. These rows follow actual branches
and calls. They use numeric operands because the history records no bank number.
The `>` row starts at the current pc. It and subsequent rows decode the current
memory mapping in address order. Each row shows its mapping and any active
breakpoint. Unreadable bytes show `--` and suppress decoding. Use `live off`
for single-instruction stops. History is bounded by the session's 4096 starts
per CPU and can be shorter after replay. `back` and `seek` discard future
starts. Neither edits the annotations.

Both `dis --labels` and `debug --symbols` accept Kick Assembler `-debugdump`
and ld65 `--dbgfile` output. The importer reads address labels and qualifies
nested ld65 names with underscores. Ambiguous debug names are omitted.
`export game.asm kickass` writes flat `.label` definitions. Rename dotted
symbols before exporting them.

Use `--annotations game.json` with `dis`, `info` or `xref` to reuse saved
C64 RAM labels, typed regions and comments. Explicit `--labels` and `-D`
override these names. Use `debug` for cartridge images and annotations
specific to a drive, ROM or I/O mapping. The debugger restores all mappings.

`--symbols FILE` (also `--labels`, repeatable) imports labels after
`--annotations FILE`. Names are case sensitive. Use a name wherever a debugger
command takes an address, `$FACE` for a numeric address that could name a
symbol, and `@name` in expressions such as `print cpu(@counter)`. Commands
resolve names when issued. Each label belongs to the CPU and storage visible
when defined or imported, including the cartridge bank. A symbolic `break`
or `until` waits for that mapping. A numeric breakpoint matches all mappings
at the address. Each CPU has one breakpoint per address, and watchpoints
observe address ranges across mappings. Switch CPU or bank before importing
its labels. Use `save` to keep edits between sessions. The annotation file
contains no machine state or breakpoints.

#### Typed regions

```sh
jennings-handler debug game.prg --do "region 3000-301f words scores; dis scores 4; save game.json; export game.extents extents"
jennings-handler dis game.prg --extents game.extents
```

`region` uses inclusive hex addresses in one mapping. Regions cannot overlap
in that mapping. Choose `bytes` for individual bytes, `words` for little-endian
words, `code` or `vector` for code pointers, and `rts` for return addresses that
the CPU increments on return. Word and pointer tables require an even byte
count. The live and `dis` windows show the data at its current value. Pointer
rows name their target when a symbol is available. The current instruction
and recorded execution always decode as instructions. Export uses dejennings'
exclusive end addresses.

### Conditions and execution

Expressions (`jennings_handler.expr`) are integers over `a x y sp p pc cycle frame line lc port bank`
and `cpu() ram() rom() io()` of an address, with `+ - * / % & | ^ << >> ~`, comparisons,
`and or not` (or `&& || !`); `$` and `0x` are hex. They are parsed by Python's `ast` and walked,
never `eval`ed.

How it works, each part a library call:

- A step is vagrant-moses' `Machine.run(cycle + 1, boundary=True)`; a run is `Machine.run` to
  an instruction boundary. Breakpoints are the machine's native pc breakpoints
  (`Machine.breakpoint`, one per address; `next` and `until` add one on their return or target
  pc for the command), which stop at the decode before the instruction runs (`last_stop`
  reason `break`) and never at the decode a run starts on, so `run` leaves the breakpoint it
  stands at. Conditions are checked at each arrival.
- Watchpoints are the machine's native data watchpoints (`Machine.watchpoint`, one per
  `watch`), checked on the CPU's own loads, stores, read-modify-writes, pointer reads and stack
  accesses (not opcode or operand fetches, nor the host). A hit stops the run at the next decode
  after the access (the handler's first decode when an interrupt is taken first) and its
  condition is evaluated there over the access (`Machine.last_stop`: the watchpoints it met,
  whether it wrote and the chip it reached); a false one runs on. An access meeting several
  watchpoints stops when any of their conditions holds. An instruction with several watched
  accesses (`INC` under `rw`, a `JSR`'s two pushes) stops once per access at the same decode,
  oldest first. A watch hit and a breakpoint at one decode stop twice, the hit first. A read
  has no `old`. Dummy accesses (an indexed mode's access at the uncarried address, an I/O
  read-modify-write's write of the old byte) are passed over by the machine;
  `Session.watch(..., dummy=True)` stops at them too (`(dummy)` in the stop). Steps,
  `profile` and `seek` pass over watch hits and breakpoints. A replay's machine is a clone,
  which carries no watchpoints or breakpoints: the session sets them again on the machine it
  runs next.
- `who` replays a clone of the start under vagrant-moses' SMC `Recorder` to now (`writer`,
  `writes`). Each write row carries its `target` (`smc.TARGETS`:
  `ram`, `vic`, `sid`, `colour`, `cia1`, `cia2`, `io1`, `io2`), where the machine's mapping sent
  the store; `Who.target` holds the names and `who` prints each next to its row
  (`cycle N  $PC  $F0 -> $05  vic    cpu`). The current mapping selects the I/O or RAM writer. A store to RAM, the
  VIC, colour RAM or a CIA has its `old`: the RAM byte, or the register as a side-effect-free
  read returned it before the store (a read-modify-write's double store shows the last value
  stored and the register before the first). SID and the I/O expansion areas have no such read:
  their rows show `--` for the old value, as a watch stop does (`was --`; the machine's `old`
  there is the RAM byte under the chip), and a watch condition reading `old` does not hold there.
- Reverse execution: jennings `replay.Checkpoints(pin_first=True)` of the machine every interval
  (256 kept besides the start, which is never dropped), run by `Machine.run(limit, boundary=True)`;
  `back` and `seek` replay from the latest one before the target, the start when the target is older
  than the kept ones, and a replay passing a checkpoint whose `Machine.digest()` differs is an
  error.
- Drives: a session on a machine with drives attached (`Session(machine, drives=...)`, or
  `Session(machine)` after vagrant-moses' `Machine.attach_drive`) has every command, reverse execution, `who` and `profile` included:
  `clone()` copies the drives with their disks and `digest()` covers the serial bus. A machine
  that refuses `clone()` (vagrant-moses refuses it with the SMC recorder armed) runs forward
  only: `back`, `seek` and `who` are errors.
- A drive's breakpoints and watchpoints are vagrant-moses' drive stops (`drive_breakpoint`,
  `drive_watchpoint`, numbered per unit), set and cleared with the C64's. Any CPU's stop ends a
  run with the whole machine at one moment: the drive before the instruction (a breakpoint) or
  after the access (a watch), the C64 at its first instruction start after it and the other
  drives within an instruction (`last_stop.unit` names the CPU). The C64's steps pass over the
  drives' stops as over its own, running on until the C64 has moved.
- A drive step is vagrant-moses' `drive_step(unit, limit)`: the run ends where the drive starts
  its next instruction (`Stop.reason` `step`, or `interrupt` at a handler's first instruction),
  passing over the C64's and the other drives' stops met first. `next` and `finish` step it so,
  checking the drive's breakpoints and every CPU's watch hits at each; `until` sets one
  breakpoint.
- Checkpoints are taken where no CPU has a hit or breakpoint stop waiting (`pending_hits(unit)`,
  `pending_break(unit)`) and no drive waits for a step (`pending_step(unit)`), drive stops
  included: a checkpoint at a drive stop records the drive and its cycle, and a replay reaching
  that checkpoint's C64 cycle runs there by `run_until_drive(unit, cycle)`, which stands the
  machine where the stop stood it (the same digest). `seek` forward clears the stops first.
- The C64's `back N` counts executed instructions using the native history ring. If the ring
  lacks enough starts or a checkpoint needs verification, the debugger replays the relevant
  intervals on clones with history armed. A reset starts at the entry PC before its first
  opcode fetch. Reverse stepping to that instruction restores the pending fetch.
- Each drive's instruction history is armed on the live machine (`drive_history_arm`, 4096
  starts) and kept across replays up to where the drive stands after them. A drive's `back N`
  takes the Nth instruction start back from that history, or, when it holds fewer, from the
  history of a clone of the latest checkpoint at least N starts back run to the drive's present
  cycle (`run_until_drive`); then it replays from the latest checkpoint before that start
  (`Checkpoints.seek`) and runs to it by `run_until_drive`. The machine it reaches has the
  digest the forward run had there. `who` on a drive replays a clone of the start under a drive
  watchpoint on the byte (`dummy=True`), keeping the writes before the drive's present cycle.
- The profile is vagrant-moses' native call-stack profile (`profile_arm`, `profile`,
  `profile_disarm`): each instruction's cycles, from its opcode fetch to the next, to the routine
  on the shadow stack when it was decoded (a frame opens at a `JSR` target or an interrupt
  handler and closes once the stack rises above it), and each cycle to the raster line the beam
  is on in it, so an instruction crossing a line counts to both. Routines entered both by `JSR`
  and as a handler are one row. Routine and line totals both equal the run's cycles; the
  routines and calls are those the decode hook the app used before gave (`tests/profref.py`).

### Serving the machine

`jennings-handler serve IMAGE [--host 127.0.0.1] [--port 6502] [--history N]` boots IMAGE as
`debug` does (its options: `--file`, `--base`, `--kind`, `--entry`, `--song`, `--stub`, the
inputs, `--drive`, `--no-drive`; a `.crt` attached, a `.tap` in the datasette) and serves the
machine to VICE binary-monitor clients (vagrant-moses `binmon.serve`) until one sends QUIT.
Use `--port 0` or the debugger command `serve 0` to let the OS select a port. The server prints
the bound address once it is listening.
`--history` is the CPU history kept per CPU (default 65535, 0 none). The protocol has no
authentication: it binds to 127.0.0.1 by default, and a host that is not a loopback address
gets a warning on stderr. Memspace 0 is the C64, 1 to 4 drives 8 to 11; a drive checkpoint
stops the whole bus.

```
$ jennings-handler serve mw.d64 &
serving mw.d64 on 127.0.0.1:6502 until QUIT (VICE binary monitor)
$ python
>>> from vice_driver.binmon import BinMon, CHECK_EXEC, CHECK_STORE
>>> c = BinMon(auto_resume=False); c.connect()
>>> at = c.checkpoint_set(0x0502, op=CHECK_EXEC, stop_when_hit=True, memspace=1)
>>> c.wait_for_checkpoint(at.checknum, timeout=60)
>>> r = c.registers_get(memspace=1); hex(r[3]), hex(r[0]), c.mem_get(0x0510, 0x0510, memspace=1)
('0x502', '0x5a', b'\x00')
>>> c.checkpoint_delete(at.checknum)
>>> p = c.checkpoint_set(0x0510, op=CHECK_STORE, stop_when_hit=True, memspace=1)
>>> c.wait_for_checkpoint(p.checknum, timeout=60)
>>> c.mem_get(0x0510, 0x0510, memspace=1), [hex(h.pc) for h in c.cpuhistory_get(2, memspace=1)]
(b'Z', ['0x500', '0x502'])
>>> c.quit()
```

`serve [PORT]` in `debug` serves the session's machine the same way on 127.0.0.1 and returns to
the prompt at QUIT. A client can change anything, so the session's reverse history, `who` and
the drives' histories start anew where the client leaves the machine.

## Disk directories and new images

```sh
jennings-handler disk list collection.d64 --json
jennings-handler disk create demo.d71 intro.prg main.prg --label DEMO --disk-id A1
jennings-handler disk create intro.p00 intro.prg
```

`disk list` reads directory slots and free blocks on D64, D71 and D81 images without
following the file chains. The text listing marks unclosed files with a leading
asterisk and locked files with a trailing angle bracket. JSON includes the first
track and sector of each entry.

`disk create` formats a new disk and writes PRGs in argument order. The file
name on disk is the uppercase input stem, up to 16 PETSCII bytes. P00 takes
one PRG. An existing destination is never overwritten.

## Source dialects

```sh
jennings-handler dis game.prg --source --check > game.a
jennings-handler dis game.prg --source --dialect 64tass > game.asm
jennings-handler dis game.prg --source --dialect kickass > game.asm
jennings-handler dis game.prg --source --dialect ca65 > game.s
```

ACME is the default and supports `--check`. Each other dialect needs a
single listing with disjoint load ranges. The dejennings
[source guide](https://github.com/anarkiwi/dejennings/blob/v0.8.0/docs/api.md#source-dialects)
covers relocation, byte-preserving encodings and the ca65 linker configuration.

## Inline data after JSR

`dis` uses dejennings to follow a callee that pulls its return address and
scans the bytes after the call. A terminator or length can determine which
instruction runs next. The listing resumes at the adjusted RTS destination
or follows a consumed frame's jump. Each call to the same routine can skip
a different amount of data. Use `dis IMAGE --source --check` to verify the
generated ACME against the original bytes.

The analysis follows alternative paths over visible immutable bytes,
including nested helpers that share a pointer. Each path keeps its own
stack and scratch memory. The listing retains all proven continuations.
If any path cannot be established, ordinary fallthrough remains. Other
entry points and observed instruction starts still take precedence.

## Reading observed data types

`dis --run` and `why` label indexed pointer pairs by the instruction that uses
them. Two indexed loads through the same index must supply adjacent zero-page
stores followed by an indirect access or jump, or two pushes followed by RTS.
The observed control targets must match the table. Adjacent low and high bytes
form words. Split pointers keep both addresses in their annotations.

The VIC-II and CIA2 registers at the end of the run select the 1000-byte
screen matrix, sprite pointers and enabled sprite data. In text mode,
`why` also identifies immutable source bytes loaded and stored to the screen
through the same index, with matching observed offsets. A selected character
generator covers 256 glyphs, or 64 in extended background mode. In bitmap
mode the matrix supplies colours and the bitmap covers 8000 bytes. Only
accessed RAM bytes receive these roles. The VIC's character ROM windows and
unused padding are excluded. Stage listings use the registers at each
stage's cut. These labels describe the selected memory at that snapshot.
For the layout at each access, use [`why IMAGE access:ADDR`](analysis.md#cpu-accesses-and-value-provenance).
Use `why IMAGE origin:ADDR` for the data behind a store.
Colour RAM annotations require an observed I/O access, so a write to underlying
RAM alone does not qualify.

## Raster evidence in program listings

```sh
jennings-handler dis demo.prg --run --frames 60 --pixel 80 40
jennings-handler info demo.prg --run --frames 60 --pixel 80 40 --json
jennings-handler why demo.prg pixel:80,40 --frames 60
```

The program replay streams bus writes across all stage cuts. `VIC` notes
at a store identify the physical bytes that supplied a displayed pixel.
The final listing also labels observed data rows with each role seen in
the active window. A bitmap byte may also serve as a character glyph.
Screen text and bitmap colours can share a latched matrix address.
These observations cover the run. The separate snapshot annotations
above describe the layout selected at the cut, including unused glyphs.

`info --run` groups the selected regions by frame and raster interval.
In JSON, `header.raster.regions` lists the layouts and
`header.raster.pixels` lists the requested points. Repeat `--pixel X Y`
to inspect several points in the last complete active window. If the run
has only partial frames, a point must lie within the observed portion.
A program frame number is the machine's absolute beam frame.
`dis --run` attaches the selected points to the instructions supplying
them and prints their fetch details on standard error. SID call analysis
has no continuous program raster.

Use `why IMAGE pixel:X,Y` for the fetched addresses, values, CPU stores
and cycles, including final palette and sprite selection. `why IMAGE ADDR`
includes an example pixel per role and writer. `why IMAGE pc:ADDR`
identifies the displayed bytes supplied by the instruction. A program
snapshot saved by `--save` retains this evidence for offline queries.

## Display a VIC-II frame

```sh
jennings-handler display demo.prg --frames 60 --png frame.png
jennings-handler display demo.prg --frames 60 --pixel 0 0 --pixel 160 100 --json
```

For programs with ROMs, `display` uses the launch sequence of `--run` and
`why`, including media, scheduled inputs and drives. SID files and `--stub`
use the native debugger session. With `--stub`, boot is skipped and the
character ROM contains zeros. `--frames N` selects the last of N complete
rasters. Analysis uses an elapsed cycle budget and selects the last complete
active window when possible. Check the absolute frame numbers when starting
mid-frame. The PNG shows
the 320 by 200 active window using the default x64sc PAL palette.

The report groups screen, character, bitmap and sprite regions by their
raster lines and visible horizontal intervals. Screen bytes latch on
bad lines and can remain on display after the program switches VIC banks.
The region size is the size of the selected layout. `--pixel X Y` identifies
the specific bytes used at that point, including a sprite's pointer and the
graphics under it. The upper left pixel is (0, 0) on raster line 51. Each
source names the device, address and value. A writer identifies the latest
store before the fetch, or `initial` for data present when capture started.

JSON adds the VIC-II and CIA2 bank register timeline, including setup writes.
The frame and line in each event are machine beam coordinates, and column
is a zero-based CPU cycle within the line. Pixel source cycles are absolute
machine cycles. The renderer samples at CPU cycle resolution. It does not
model subcycle colour latency, open borders, sprite crunch, unstable bad
lines, cartridge overrides of VIC memory or analogue output.

## Cartridge aliases

A run that fetches a chip in another window gets a separate listing keyed by
chip, bank and window base. For example, `romh0_e000` holds an Action Replay
freeze handler reached through Ultimax. Its NMI entry, instruction bytes,
transfers, accesses and raster notes follow the observed mapping. The normal
ROML view remains at `$8000`. Both `--run` and `--run --stages` list these
additional windows once per run.

## VICE and native monitor sessions

Start with `debug --connect HOST:PORT` to attach to a trusted binary monitor.
Use `debug --vice IMAGE` to autostart a read-only local image in vice-driver's
Docker container. The container stops when the session ends. An attached server
stays available. The monitor protocol has no authentication.

Use `--do`, `--script` or interactive commands. Addresses are hexadecimal and
counts decimal. `cpu main` and `cpu 8` through `cpu 11` select the space for
`regs`, `mem START END [BANK]`, `until ADDR` and `history N [FILE.npy]`.
`until` installs a temporary checkpoint and fails on another stop or timeout
(default five seconds, set with `--timeout`). `step [N]` and `next [N]` are
main-CPU commands. Use `keys 'RUN\r'` to feed text. `tap SHIFT A` and
`screen [hex]` use monitor extensions. The native server also supports screen snapshots. `display FILE.png` needs framebuffer
and palette support. Snapshot paths in `save FILE.vsf` and `load FILE.vsf` are
on the server. History and PNG paths are local.

`history-diff A.npy B.npy` compares vice-driver instruction histories from
the first row, including registers and opcode bytes. Align both runs at the
same checkpoint and use the same history depth. Add `--clock` for absolute
cycles. Exit codes are 0 for equal, 1 for different and 2 for invalid input.

## Expansion memory and tape files

For a static listing, supply a raw dump of 1 to 256 complete 64 KiB banks.
`dis`, `info` and `xref` take repeatable hexadecimal `--reu-bank BANK[:ENTRY]` selections.

```sh
jennings-handler dis game.prg --reu data.reu --reu-bank 01:1000 --reu-bank 01:1100
jennings-handler xref game.prg --reu data.reu --reu-bank 0A:2000 --io
```

Only selected banks are read. Entries in the same bank share a section
such as `reu01`. Addresses are offsets within that bank. Omitting the entry
adds no code start. Static listings do not infer DMA relocation or accept
`--run` with these options.

Use `debug IMAGE --reu FILE` or `serve IMAGE --reu FILE` to attach a raw
17xx image to a program. In the local debugger, `reu` reports capacity,
`reu save PATH` creates a raw image, and `reu mem BANK LO HI` and
`reu dis BANK LO HI` inspect an inclusive hexadecimal range within one
64 KiB bank. Disassembly uses the offsets within that bank as CPU addresses.

`tape list IMAGE` shows KERNAL, Turbo Tape 250, Bleepload, Bleepload Special, Ace of Aces, US Gold, Freeload, Flashload and Atlantis files and unreadable sections in tape order.
`tape analyse IMAGE` includes the ten most common full-wave lengths in cycles.
`tape extract IMAGE --out NEWDIR` writes complete programs with load addresses
using numeric filenames corresponding to the listing. Unknown pulses remain
unclassified.

### Replaying inputs and inspecting live state

Use `--chord 100:3:SHIFT+A` to press both keys at frame 100 and release
them at frame 103. The same key aliases work in the remote `tap` command.
A local `wait ram($0400)==1` checks instruction boundaries, and
`wait screen READY.` samples text at the current stop and once per frame.
The session's `--frames` budget bounds both commands. Use `screen`,
`screen hex` or `screen info` for text, screen codes or VIC memory bases.

The local `bus FILE FRAMES` command runs a fork and saves a revice RBT1
stream of bus writes. `history-diff --bus A B` compares addresses, bytes and
writing PCs in order, skipping reads and dummy accesses in external traces.
Use `--clock` to include absolute cycles. Align both traces at the same
starting point. The first differing write is numbered from zero.

With expansion RAM, `reu dma FRAMES` runs a fork and shows each DMA cycle,
operation, bus direction, both addresses and the byte transferred. `reu`
recognizes NUVIE images and reports their frame count and music flag.

### SID replay

Use `sidtrace tune.sid --song 1 --frames 100 --replay-state` with the
`sid` extra to replay a single chip's captured writes from power-on.
The JSON describes oscillator and envelope states and filter registers
one cycle after the final write. The replay includes initialization.
