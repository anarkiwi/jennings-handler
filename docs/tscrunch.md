# TSCrunch

```sh
jennings-handler unpack demo.prg --output recovered
jennings-handler unpack asset.bin --format tscrunch --base 2000 --output asset
```

Automatic detection accepts the C64 TSCrunch 1.3.2 self-extracting loaders
for `-x`, `-x -b` and `-x2`. It checks the loader fingerprint, relocation
fields and compressed stream through its final terminator. The manifest
records the output address, byte count and post-decompression entry point.
For a memory stream supply its destination in hexadecimal. In-place `-i`
streams are unsupported.

To regenerate fingerprints, run `python tools/ts_signatures.py PATH/boot_code.h`
using [TSCrunch 1.3.2](https://github.com/tonysavon/TSCrunch/tree/16f7376d04c91b71477cd2159b4dedf0f1d8995c).
With the upstream `tscrunch` encoder on PATH,
`pytest tests/test_tscrunch.py` also checks all three loaders against
freshly encoded data.
