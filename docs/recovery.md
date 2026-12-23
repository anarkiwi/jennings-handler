# Recover packed programs

```sh
jennings-handler unpack game.prg --output recovered --all-stages --frames 100 --json
jennings-handler unpack packed.prg --output bytes --proto 7
jennings-handler unpack data.b2 --format b2 --output art
jennings-handler unpack bitmap.lz --format doynamite --base 2000 --output picture
```

Choose a new directory. The manifest names each extracted PRG, its start
address, byte count and recognition evidence. The source hash covers the
input file. Each payload hash covers decoded bytes before the PRG load word.
An unknown format returns exit status 2. With `--all-stages`, executable
inputs also produce a [stage manifest](usage.md#--run), including when
no packer was identified. Stage images contain the whole RAM at observed
execution cuts and can include unrelated memory.

| Format | Accepted input |
|---|---|
| Exomizer | BASIC SFX and forward or backward mem PRGs. Use `--proto N` for the mem protocol, default 39. |
| Pucrunch | Standalone `-c0` or a matching C64 loader with a complete token stream. |
| ByteBoozer 2 | C64 executable or `--format b2` with both load and destination words. |
| Doynamite 1.0 | `--format doynamite --base HEX` for regular streams with default offset lengths. |
| [TSCrunch](tscrunch.md) | C64 executables or memory streams with an explicit destination. |

For streams lacking a distinctive header, the explicit format selects a
decoder. Successful decoding establishes structural consistency. These
streams lack checksums, so compare against known bytes when available.
The decoders bound output to C64 memory. Custom loaders, headerless
variants with different tables and streaming windows may be unsupported.

Loader fingerprints exclude patched fields. Regenerate the Pucrunch table
with `python tools/pu_signatures.py PATH/pucrunch.h` and format with Black.
The CI encoders use [Pucrunch](https://github.com/mist64/pucrunch/tree/c64424c52e4ea7312b0986de007f784548cf6365)
and [ByteBoozer 2](https://github.com/luigidifraia/ByteBoozer2/tree/2fb40ffbba7e83a311ec8a37316fb75119594cab).
The raw Doynamite fixture uses the [1.0 encoder](https://csdb.dk/release/?id=118678).
