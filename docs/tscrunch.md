# TSCrunch

```sh
jennings-handler unpack demo.prg --output recovered
jennings-handler unpack inplace.prg --format tscrunch-inplace --output data
jennings-handler unpack asset.bin --format tscrunch --base 2000 --output asset
```

Automatic detection accepts the C64 TSCrunch 1.3.2 self-extracting loaders
for `-x`, `-x -b` and `-x2`. It checks the loader fingerprint, relocation
fields and compressed stream through its final terminator. The manifest
records the output address, byte count and post-decompression entry point.
For a memory stream supply its destination in hexadecimal. For an in-place `-i`
PRG, use `--format tscrunch-inplace`. The decoder reads the destination from
the header, verifies that the decoded prefix fits before the unread stream,
and restores the displaced byte at the start of the literal tail. This tail
has no separate length or checksum, so truncation after the end marker can
go undetected.

To regenerate fingerprints, run `python tools/ts_signatures.py PATH/boot_code.h`
using [TSCrunch 1.3.2](https://github.com/tonysavon/TSCrunch/tree/16f7376d04c91b71477cd2159b4dedf0f1d8995c).
With the upstream `tscrunch` encoder on PATH,
`pytest tests/test_tscrunch.py` also checks all three loaders and in-place mode against
freshly encoded data.
