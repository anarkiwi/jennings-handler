"""Released programs through the app: defMON, a packed editor on a disk, and The Sentinel, a
fast-loading tape that decrypts itself. ``fixtures.toml`` pins them (pyfixturecache)."""

import hashlib

import dejennings
import numpy as np
import pydexomizer
import pytest
from conftest import prg, run_cli
from vagrant_moses import roms

import jennings_handler as jh
from jennings_handler import identify, run

pytestmark = pytest.mark.skipif(not roms.roms_available(), reason="no real C64 ROMs")

DEFMON, DEFMON_START = "DEFMON-20201008", 0x0800
#: What defMON's editor heads its first pattern column with.
EDITOR = "VOC0"
BOOT = ("--do", "run 14000000; screen", "--frames", "900")

#: Frames The Sentinel's tape takes to load and decrypt; where the decryptor ends, and the
#: engine it decrypts.
TAPE_FRAMES, DECRYPTED = 10700, 0xBF5B
ENGINE = slice(0x5A00, 0xB600)
ENGINE_SHA256 = "20ce25f8e6ecb9af27666bc39195a97c5a3524f2395d2427ce3f0f40cd401665"


@pytest.fixture(name="defmon", scope="module")
def fixture_defmon(fixture_cache):
    return fixture_cache("defmon")


@pytest.fixture(name="sentinel", scope="module")
def fixture_sentinel(fixture_cache):
    return fixture_cache("sentinel")


def test_defmon_unpacks_itself_and_starts(defmon):
    code, out, _ = run_cli("debug", str(defmon), "--file", DEFMON, *BOOT)
    assert code == 0 and EDITOR in out


def test_defmon_starts_from_its_unpacked_image(defmon, tmp_path):
    packed = dict(jh.members("disk", defmon.read_bytes()))["disk/" + DEFMON]
    sfx = pydexomizer.decrunch_sfx(packed)
    path = tmp_path / "unpacked.prg"
    path.write_bytes(prg(sfx.start, bytes(sfx.data)))
    entry = "%04X" % DEFMON_START
    code, out, _ = run_cli("debug", str(path), "--entry", entry, *BOOT)
    assert code == 0 and EDITOR in out


def test_defmon_unpacks_without_running(defmon, tmp_path):
    packed = dict(jh.members("disk", defmon.read_bytes()))["disk/" + DEFMON]
    sfx, root = pydexomizer.decrunch_sfx(packed), tmp_path / "out"
    code, _, err = run_cli("unpack", str(defmon), "--file", DEFMON, "--output", str(root))
    assert code == 0, err
    ((hit, data),) = identify.recover(jh.load(defmon, file=DEFMON))
    assert (hit["variant"], hit["entry"]) == ("C64F", DEFMON_START)
    assert data == bytes(sfx.data)
    assert (root / "payload0.prg").read_bytes() == prg(sfx.start, data)


def test_the_sentinel_lists_its_tape(sentinel):
    with pytest.raises(dejennings.LoadError, match="pick one with --file"):
        jh.load(sentinel)
    boot = jh.load(sentinel, file="SENTINEL")
    assert boot.header["load"] < 0x0400


def test_the_sentinel_loads_and_decrypts_itself(sentinel):
    image = jh.load(sentinel, tapes=False)
    (state,) = run.states(image, TAPE_FRAMES, ["pc=$%04x" % DECRYPTED])
    engine = np.asarray(state.ram, np.uint8)[ENGINE].tobytes()
    assert hashlib.sha256(engine).hexdigest() == ENGINE_SHA256
