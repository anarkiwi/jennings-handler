# SID sample playback and extraction

Install `jennings-handler[sid]`. Use a new filename for each export.

```sh
jennings-handler digi tune.sid --song 1 --frames 600 \
  --writes all.csv --samples codes.csv --wav performance.wav \
  --trace events.csv.zst --svg density.svg > activity.json
```

The native machine boots the decoded PSID or RSID under the SID driver.
The header supplies the clock, SID addresses, models and default song.
Songs start at one. BASIC RSIDs require a BASIC interpreter and are
unsupported. Raster periods are counted from driver reset, including
initialization. They can contain multiple interrupts. The
[per-call trace](analysis.md#sid-register-writes) groups writes by
play call or interrupt instead, so equal counts of these two units
can produce different windows.

| Output | Contents |
|---|---|
| JSON | Clock rate, absolute cycle range, interrupt totals and per-register activity. Mean Hz uses intervals between the first and last writes. Each common period is a cycle gap followed by its occurrence count. |
| `--writes` | All writes, including unchanged values. Cycle is absolute. Frame, chip and register offset start at zero. |
| `--samples` | Timed sample candidates. Voice numbers start at one. Each pulse register write records the resulting 12-bit width, including intermediate values between the low and high writes. |
| `--trace` | [sidtrace CSV](https://github.com/anarkiwi/sidtrace/blob/main/docs/csv-format.md) with register changes, interrupt raises, handler entries and returns. A `.zst` suffix enables Zstandard. |
| `--wav` | 44.1 kHz signed 16-bit reSIDfp playback from reset, one channel per chip in header order. |
| `--svg` | Writes per video period. Lanes scale independently to their labelled peaks. |

A volume candidate is the low nibble of register `$18`. With all three
voices configured for the [Mahoney preset](https://github.com/anarkiwi/vagrant-moses/blob/main/docs/digi.md)
and its filter setup, `mahoney-preset` retains the entire byte.
`test-pulse` requires a pulse waveform with TEST set. Other pulse writes
are labelled `pulse`. These describe register states. Music, initialization
and sample playback can share the same states. Listen to the WAV and
inspect timing before assigning a player family. The codes are device
settings, not recovered original PCM amplitudes.

## Rebuild references

For `--c`, [install the LLVM tools](https://github.com/anarkiwi/deity-informant/blob/main/docs/cgen.md#llvm-tools)
with LLVM 22's `mlir-opt`, `mlir-translate`, `opt` and DI's `di-state` on PATH.
Rebuild `di-state` from the installed wheel after upgrading deity-informant.
Check the compiler installation with
`irbridge resolve --major 22 --tool mlir-opt --tool mlir-translate --tool opt`.
The test image records its resolved paths and versions in `/usr/local/share/llvm-toolchain.json`.
Omit `--c` to generate the other artifacts without LLVM.

```sh
pip install 'jennings-handler[sid]'
python -m jennings_handler.digi_refs --hvsc /path/to/C64Music --output build/examples --c
```

Choose `--player mahoney_8bit`, `d418_4bit`, `galway`, `frodigi` or
`oversample` for one of Smold, Nemesis the Warlock, Galway-tune,
FRODIGI and 3_Oversample. The first four names preserve the original
sid-digi fixture labels. 3_Oversample supplies an interrupt-driven
sub-frame volume stream. Without `--hvsc` or `HVSC_ROOT`, the command
fetches the selected files from an HTTPS HVSC mirror into `SIDCACHE`
(default `build/sidcache`). Keep generated material local.

Each new player directory contains source identification and SHA-256,
a dejennings listing, entry symbols, a per-call register dump, the JSON
activity report and all five exports. The optional `--c` uses
deity-informant to translate the entry points to C and a data header.
Check the trap count in `meta.txt`. Indirect or self-modified paths may
remain unresolved. These are static analysis aids. They have not been
verified as equivalent standalone players.
