# Recover packed programs

```sh
jennings-handler unpack game.prg --output recovered --all-stages --frames 100 --json
jennings-handler unpack packed.prg --output bytes --proto 7
jennings-handler unpack loader.prg --entry 1000 --observed --frames 50 --output observed
jennings-handler unpack table.00 --format exomizer-mem --encoding table --output map
jennings-handler unpack nested.prg --recursive --output layers
jennings-handler unpack levels.bin --format exomizer-level --output maps
jennings-handler unpack gfx.bin --format exomizer-raw --direction backward --base 4000 --output gfx
jennings-handler unpack music.lz --format doynamite --window 512 --base 0 --output music
jennings-handler unpack data.b2 --format b2 --output art
jennings-handler unpack bitmap.lz --format doynamite --base 2000 --output picture
```

Choose a new directory. The manifest names each extracted PRG, its start
address, byte count and recognition evidence. The source hash covers the
input file. With `--format`, `--file NAME` decodes that file of a disk, tape
or archive, named in the manifest as `file`. Each payload hash covers decoded bytes before the PRG load word.
Each recovered PRG gets a matching ACME `source` file. Dejennings
disassembles from known entry points, preserving other bytes as data.
Jennings checks that assembling the source reproduces the exact address
and payload. If the image wraps or validation fails, the manifest records
`source_error` and keeps the PRG. To produce a raw binary, run
`jennings-acme -o payload.bin recovered/payload0.asm`. The PRG adds
a little-endian load address to that binary.

An unknown format returns exit status 2. With `--all-stages`, executable
inputs also produce a [stage manifest](extract.md), including when
no packer was identified. Stage images contain the whole RAM at observed
execution cuts and can include unrelated memory. Inspect
`post_unpack_entries` and the corresponding stage’s `executed_ram` ranges
to locate candidate payloads in an unknown loader.

## Custom loaders

Use `--observed` to replay the input and extract candidate PRGs alongside
any recognized formats. This requires the C64 ROMs and an executable input.
Use `--entry HEX` if the program lacks a SYS line. `--all-stages` enables
this recovery automatically when static recognition finds no payload.
Both replay modes accept [timed input and drives](usage.md#--run), such
as `--joy 1:2:fire` for a loader waiting for joystick fire.

For each first execution that triggers a stage cut, the `observed` row
identifies the stage index, entry and cycle. Recovery expands from the
entry over contiguous physical RAM stores preceding the cut, including
writes of unchanged values, and reads the bytes at that cut. Unwritten
gaps end the region. This also captures relocations, intermediate stubs
and self-modifying instructions. Adjacent unrelated stores can extend a
region. These are candidates for inspection, with no inferred packer name.

## Recognized formats

| Format | Accepted input |
|---|---|
| Exomizer | BASIC SFX and forward or backward mem PRGs. Explicit raw, level and SFX formats are described below. |
| Pucrunch | Standalone `-c0` or a matching C64 loader with a complete token stream. The loader gives the size of its rank table. Uses the execution address when present. The BASIC loader has no jump operand. |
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
The native 6510 replay records each disjoint RAM region written during
the low-memory decrunch phase, largest first, with the final jump target
and cycle count. Writes entirely below `$0400` belong to the loader
workspace for this model and are omitted. Other writes may include
effects or temporary storage. A zero-filled gap written by the loader is
part of one contiguous region.

For Exomizer 3.1.2 `-E` files, point `--encoding` at the separate binary
table and unpack one numbered output file at a time. Level files that
share a table can also be concatenated in stream order. Choose
`--format exomizer-raw`, `exomizer-level` or `exomizer-mem` as appropriate.
Supply the same protocol, direction and reversal flags as the encoder.
The table digest is recorded as `encoding_sha256`. A table with the wrong
contents can produce plausible bytes. The format has no checksum.
Regular mem files include a load word that `-E` outputs omit. The mem and
level defaults are backward.

## Doynamite

Supply the original destination in hexadecimal and match the encoder's
`--per-page` and `--offset-lengths` settings. For example,
`--offset-lengths 2/5/7/11:3/6/9/12` supplies four increasing bit widths
for short matches followed by four for long matches. Alternatively,
`--offset-tables offsets.asm` reads the encoder's `--emit-offset-tables`
output and checks both adjustment tables against the encoded widths.
The parser reads only the generated table layout. It executes no assembly.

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
