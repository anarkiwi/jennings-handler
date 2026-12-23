# Extract unpacking stages

```sh
jennings-handler dis game.prg --run --frames 100 --stages --extract cuts > listing.txt
```

Choose a new directory. Each [stage](usage.md#--run) gets a raw 64 KiB
physical C64 RAM image and a JSON file of observed awhbitahl facts.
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
- `facts` names the stage's `awhbitahl.trace.Facts` file. Load it with
  `Facts.loads(path.read_text())` to inspect executed addresses, interrupt
  entries, per-instruction bank mappings and copy sites.
- `copies` lists observed transfers during this stage as
  `[destination, source, length, under_io]`. Look in the preceding stage
  for copies that produced a cut's code. `copies_dropped` reports losses.

All exports have `resumable: false`. Exact resumption would also require
device timing, chip internals and attached media state. Use the images for
static analysis and the original program and input options for replay.
