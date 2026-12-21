# Starfall · from packed PRG to playable source

[Watch the animation](starfall.png) · [Original ACME program](examples/starfall.a) · [Acceptance test](../tests/test_starfall.py)

Collect falling stars with the ship. Use joystick port 2 to move up or down.
Hold left to reverse. The ship flies right when the stick is centred.

## Build and play

From the checkout, install the development dependencies, Exomizer 3.1.2
and the DejaVu Sans Bold and Sans Mono fonts. The demo uses the C64 BASIC,
KERNAL and character ROMs. The [CI image](../docker/Dockerfile) shows how
to build Exomizer and fetch verified ROMs. Set `EXOMIZER` for a binary
outside PATH and `DEJAVU` for a nonstandard font directory.

```sh
pip install -e '.[dev,sid]'
python -m tools.starfall_demo
cd build/starfall
jennings-handler dis packed.prg --run --frames 12 --stages > stages.txt
jennings-handler dis recovered.prg 2151-216e --entry 2000
jennings-handler dis recovered.prg 21b6-21ce --entry 2000
jennings-handler dis recovered.prg --entry 2000 --source --check > recovered.a
```

Load `packed.prg` in a C64 emulator and type `RUN`. For `recovered.prg`
and `patched.prg`, load at the file address and start with `SYS 8192`.
The APNG is silent. The game plays a SID melody.

## Read the evidence

1. **Unpack.** [The build tool](../tools/starfall.py) assembles and packs the
   game, stops a debugger session at the known entry point `$2000`, and
   replays the interval from load to entry. Each cell on the RAM map covers
   64 bytes. Mint marks differences from load. The map holds the entry
   snapshot while the later scenes replay the recovered game.
2. **Catch the rewrite.** The raster IRQ runs at line 250. Undocumented
   `LAX $21D8` loads both A and X. Every eighth tick, `SAX $21CB` stores
   A AND X into the immediate operand of `LDX` at `$21CA`. That instruction
   selects the next note. The static source retains the initial operand.
3. **Find the writer.** [The renderer](../tools/starfall_demo.py) picks a
   visible sprite 0 pixel and reads its VIC-II fetch evidence. The X register
   `$D000` was written by `STA $D000` at `$216C`. The forward path adds
   one at `$2155`. The patch changes only `$2156` from `$01` to `$03`.
   Compare the same raster intervals with the joystick centred.
4. **Verify.** The tool uses the original program length to extract
   `$2000–$237F` before the first game instruction. It checks those bytes
   against the original and runs `--source --check` on the recovered image.
   The byte comparison covers the game, excluding the Exomizer wrapper
   and the deliberate patch. The demo uses assembly symbols to locate the
   patch and validate the writer.

To inspect the change interactively, step through the store and the next
instruction, then reverse one step.

```sh
jennings-handler debug recovered.prg --entry 2000 \
  --do "until 21c7; mem 21ca 2; step; mem 21ca 2; step; regs; back"
```
