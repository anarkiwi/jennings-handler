"""Generate TSCrunch loader fingerprints from tonysavon/TSCrunch boot_code.h."""

import re
import sys
from pathlib import Path

from jennings_handler.tscrunch import fingerprint


def signatures(header):
    for name, data in re.findall(r"uint8_t (\w+)\[\] = \{(.*?)\};", header, re.S):
        code = bytes(int(n, 16) for n in re.findall(r"0x([0-9a-fA-F]{2})\b", data))
        yield name, fingerprint(name, code)


if __name__ == "__main__":
    print("SIGNATURES =", dict(signatures(Path(sys.argv[1]).read_text(encoding="ascii"))))
