# Extract unpacking stages

```sh
jennings-handler dis game.prg --run --frames 100 --stages --extract cuts > listing.txt
```

Choose a new directory. Each [stage](usage.md#--run) gets a raw 64 KiB
physical C64 RAM image and a JSON file of observed deity-informant-evidence facts.
The command writes `manifest.json` last. An interrupted export can leave
partial files in the directory.

Read the stage's `entry` from the manifest and convert it to hexadecimal.
For example, reopen stage 1 at entry 49152 with

```sh
jennings-handler dis cuts/stage1.bin --base 0000 --entry C000
```

The image includes RAM under ROM and I/O. For cartridge runs the manifest
also links the original CRT. Open that file to inspect code in ROM banks.
Drive RAM files start at address zero in each drive's own address space.

## Manifest version 1

The top-level `post_unpack_entries` list identifies each candidate by
zero-based `stage` and `entry` PC. The replay observed execution at an
address rewritten after launch. This can reveal custom loaders even when
the packer is unknown. Relocation and self-modifying code also produce
cuts, so inspect the candidates before choosing a program entry.

For each candidate, `store_pcs` lists instructions that stored to that
logical address in the preceding stage. `copy_sources` lists corresponding
source addresses from that stage's observed copies. These are possible
origins. An earlier stage may have supplied the byte, and a later transfer
can overwrite a copy. Check `copies_dropped` and the per-stage facts for
mapping and coverage details.

Each row of `stages` describes a cut and the execution up to the next cut
or the end of the run. All addresses and times are decimal integers.

- `entry` is the program entry or the first execution that triggered the cut.
  `cycle` and `end` count cycles from the run's start. The initial machine
  can still be in the host's launch routine at cycle zero.
- `ram`, `registers` (including CPU port direction and data), `cartridge`
  mapping and attached `drives` describe the machine at the cut.
  `changed` lists half-open RAM ranges differing from the previous cut.
  Stage zero has no previous cut. Writes that restore the same value
  between cuts leave no difference.
- `executed_ram` lists half-open physical RAM ranges covered by observed
  instructions, including operands. Ranges exclude ROM, cartridge, CPU
  port and I/O bytes. If several mappings and opcode widths were observed
  at the same PC without per-mapping opcodes, only the common prefix is
  included. Unexecuted paths are absent.
- When the entry is in `executed_ram`, `entry_code` points to a PRG for
  the contiguous executed span containing it. The span uses bytes from
  the cut. The accompanying ACME `source` is verified by reassembly.
  A `source_error` records any source verification failure. For surrounding
  data written by an unknown loader, use [observed recovery](recovery.md#custom-loaders).
- `changed_code` intersects `executed_ram` with `changed`. This excludes
  unrelated writes such as screen updates. Code bytes can change again
  during the stage, so the cut image may differ from later fetches.
- `facts` names the stage's `deity_informant_evidence.trace.Facts` file. Load it with
  `Facts.loads(path.read_text())` to inspect executed addresses, interrupt
  entries, per-instruction bank mappings and copy sites.
- `copies` lists observed transfers during this stage as
  `[destination, source, length, under_io]`. Look in the preceding stage
  for copies that produced a cut's code. `copies_dropped` reports losses.

All exports have `resumable: false`. Exact resumption would also require
device timing, chip internals and attached media state. Use the images for
static analysis and the original program and input options for replay.
