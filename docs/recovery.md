# Recover packed programs

```sh
jennings-handler unpack game.prg --output recovered --all-stages --frames 100 --json
jennings-handler unpack packed.prg --output bytes --proto 7
jennings-handler unpack nested.prg --recursive --output layers
jennings-handler unpack levels.bin --format exomizer-level --output maps
jennings-handler unpack gfx.bin --format exomizer-raw --direction backward --base 4000 --output gfx
jennings-handler unpack music.lz --format doynamite --window 512 --base 0 --output music
jennings-handler unpack data.b2 --format b2 --output art
jennings-handler unpack bitmap.lz --format doynamite --base 2000 --output picture
```

Choose a new directory. The manifest names each extracted PRG, its start
address, byte count and recognition evidence. The source hash covers the
input file. Each payload hash covers decoded bytes before the PRG load word.
An unknown format returns exit status 2. With `--all-stages`, executable
inputs also produce a [stage manifest](extract.md), including when
no packer was identified. Stage images contain the whole RAM at observed
execution cuts and can include unrelated memory. Inspect
`post_unpack_entries` and the corresponding stage’s `executed_ram` ranges
to locate candidate payloads in an unknown loader.

| Format | Accepted input |
|---|---|
| Exomizer | BASIC SFX and forward or backward mem PRGs. Explicit raw, level and SFX formats are described below. |
| Pucrunch | Standalone `-c0` or a matching C64 loader with a complete token stream. |
| ByteBoozer 2 | C64 executables (`-c`, `-e`) report the loader's jump target. Use `--format b2` for regular and relocated (`-r`) streams or `--format b2-clipped` for `-b` output with only the destination word. |
| Doynamite 1.0 | `--format doynamite --base HEX` with optional page, window and offset settings. |
| [TSCrunch](tscrunch.md) | C64 executables, in-place PRGs or memory streams with an explicit destination. |

For streams lacking a distinctive header, the explicit format selects a
decoder. Successful decoding establishes structural consistency. These
streams lack checksums, so compare against known bytes when available.
Use `--recursive` to recognize each recovered PRG and extract nested
payloads in breadth-first order. The manifest records each payload's
zero-based `parent` index and `depth`, starting with a null parent at depth
zero. Repeated address and content pairs appear once. Only the outermost
layer takes an explicit format. `--all-stages` traces the original executable
and requires automatic recognition mode.

## Exomizer

Use `--proto N` for mem, raw and level streams (encoder `-P`, default 39).
Choose `--format exomizer-level` for concatenated segments. Each segment
produces a PRG and its manifest entry includes the source byte offset.
The default direction is backward. Select `--direction forward` for `-f`.

For `--format exomizer-raw`, supply `--base HEX` for the decoded bytes.
The default direction is forward. Use `--direction backward` for `-b` and
`--reverse` to undo `-r`. For `--format exomizer-sfx`, supply `--entry HEX`
to start at an explicit loader address or omit it to use BASIC SYS.
Emulated SFX recovery extracts the largest contiguous written region.
Check the stage images for other regions.

## Doynamite

Supply the original destination in hexadecimal and match the encoder's
`--per-page` and `--offset-lengths` settings. For example,
`--offset-lengths 2/5/7/11:3/6/9/12` supplies four increasing bit widths
for short matches followed by four for long matches.

Use `--window N` with the encoder's sliding window size, a power of two
of at least 256 bytes. This implies per-page coding. Use `--base 0` for an
uncut binary input. Windowed output can exceed 64 KiB and streams to
`payload0.bin` without a load address. Recursive PRG extraction is unavailable
in this mode.

Loader fingerprints exclude patched fields. Regenerate the Pucrunch table
with `python tools/pu_signatures.py PATH/pucrunch.h` and format with Black.
The CI encoders use [Pucrunch](https://github.com/mist64/pucrunch/tree/c64424c52e4ea7312b0986de007f784548cf6365)
and [ByteBoozer 2](https://github.com/luigidifraia/ByteBoozer2/tree/2fb40ffbba7e83a311ec8a37316fb75119594cab).
The raw Doynamite fixture uses the [1.0 encoder](https://csdb.dk/release/?id=118678).
