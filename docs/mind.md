# A Mind Is Born · one byte, two chips

[Linus Åkesson’s original release and technical walkthrough](https://www.linusakesson.net/scene/a-mind-is-born/)
explain how the music drives the graphics. This experiment uses the **256-byte
C64 executable**, not the separate SID arrangement. The diagrams show evidence
from jennings-handler. Visit the author’s page for the video, music and licence.

![Debugger walkthrough of relocation, stack graphics, linked sound and colour writes, and opcode changes](mind.png)

## Reproduce the trace

Use Linux with Python 3.12+, the verified BASIC, KERNAL and character ROMs,
and DejaVu Sans Bold and Sans Mono. Set `DEJAVU` to the font directory if
necessary. The [Dockerfile](../docker/Dockerfile) shows the CI setup.

```sh
pip install -e '.[dev]'
python -m tools.mind_demo
MIND_PRG=build/mind/a_mind_is_born.prg pytest -q tests/test_mind_trace.py
```

The [generator](../tools/mind_demo.py) fetches the PRG from the author through
pyfixturecache and verifies its SHA-256 digest. To use a local copy, set
`FIXTURECACHE_SOURCES` to the directory containing it and `FIXTURECACHE_OFFLINE=1`.
The binary, cache, rendered C64 frame (`frame.png`) and event record
(`trace.json`) stay under ignored `build/mind/`. Only the illustrated walkthrough
is written to `docs/mind.png`. The animation stretches time between events
for readability. Its cycle numbers come from the machine.

## Follow the experiment

Run the commands below from the repository root.

```sh
prg=build/mind/a_mind_is_born.prg
jennings-handler info "$prg"
jennings-handler dis "$prg" --source --check > build/mind/static.a
jennings-handler dis "$prg" --run --frames 6 --stages > build/mind/stages.txt
```

**Find the code.** The static listing can reproduce the entire file as data.
The [collector](../tools/mind_trace.py) checks that the reassembled bytes,
including the load address, match the PRG. Execution exposes the SYS entry
at `$08B1` and the copy loop. It copies 253 bytes downwards from
`$0803–$08FF` to `$0003–$00FF`, including one byte beyond the loaded range.
The jump at `$08C9` continues at `$00CC`. A byte-exact round trip alone tells
us little about which bytes the CPU executes.

**Trace the stack into a pixel.** Åkesson describes using the stack as a
character generator. Inspect the glyph fetch for pixel (16, 4) and the
`PHA` at `$00DA` that supplied it. The generator requires the entire pixel
record to agree across both commands, including frame, addresses, values,
fetch cycles and writer cycles.

```sh
jennings-handler display "$prg" --frames 6 --pixel 16 4
jennings-handler why "$prg" pixel:16,4 --frames 6
```

**Follow the melody seed.** Stop when the sequencer writes `$41` to
`$14`. Undocumented `SRE` shifts the stored byte right and XORs the
result into A. The carry selects the feedback store. Follow the resulting
byte to VIC-II background register `$D023` and SID voice 2 pulse-width
register `$D40A`. Both use its low nibble. The debugger reports instruction
stops, while the JSON records the bus access cycles.

```sh
jennings-handler debug "$prg" --do 'watch 0014 w if value == $41; run 1200f; unwatch; until 0091; step; mem 0014 1; until 0097; mem 0014 1; watch d023; watch d40a; run 3f; run 3f'
```

**Catch the rewrite.** Break at `$00D5`, then watch only writes that
change its value. Resume to the same address after each write. The operand
stays `$C3` as the opcode changes from `LDY` to `BIT` to `AND`. A read
watchpoint at `$00ED` shows how the graphics loop uses the opcode as a mask.

```sh
jennings-handler debug "$prg" --do 'until 00d5; watch 00d5 w if value != old; run 2500f; until 00d5; run 4500f; until 00d5'
jennings-handler debug "$prg" --do 'until 00d5; watch 00d5 r if wpc == $ed; run 2f'
```
