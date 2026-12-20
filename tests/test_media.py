"""Cartridge and tape images: static CRT banks and their entries, the errors of runs and
listings that cannot take them, and debugger sessions with them attached. Every CRT and TAP
is built here from original code (vagrant-moses ``write_crt``, ``kernal_tape``)."""

import dejennings
import pytest
from asm import assemble
from conftest import BASIC, gz, prg, run_cli, zipped
from vagrant_moses import cartridge as C
from vagrant_moses import roms, tape

import jennings_handler as jh
from jennings_handler import media, run
from jennings_handler.session import Session, SessionError

needs_roms = pytest.mark.skipif(not roms.roms_available(), reason="no real C64 ROMs")

COLD, WARM = 0x8009, 0x8100
SIGNED = [".word $8009", ".word $8100", ".byte $C3,$C2,$CD,$38,$30"]


def signed(*code, fill=0xFF):
    """An 8 KiB ROML bank: the CBM80 header, ``code`` at the cold start, ``RTI`` at the warm
    start."""
    lines = SIGNED + list(code)
    body = assemble({0x8000: lines})
    warm = WARM - 0x8000
    body = body.ljust(warm, bytes([fill])) + b"\x40"
    return body.ljust(0x2000, bytes([fill]))


def switching(n):
    """Magic Desk bank ``n``: the same code in each bank, storing the other bank to $DE00, then
    bumping the border; ``$9FFF`` holds ``n``."""
    code = signed("LDA #$%02X" % ((n + 1) & 1), "STA $DE00", "INC $D020", "JMP $8009", fill=0xEA)
    return code[:-1] + bytes([n])


def magic_desk():
    chips = tuple(C.Chip(C.ROM, n, 0x8000, switching(n)) for n in range(2))
    return C.write_crt(C.Cartridge(C.MAGIC_DESK, 0, 1, "SWITCH", chips))


def normal(data=None, exrom=0, game=1, chips=None, hw=C.NORMAL):
    chips = chips or (C.Chip(C.ROM, 0, 0x8000, data or signed("INC $D020", "JMP $8009")),)
    return C.write_crt(C.Cartridge(hw, exrom, game, "NORMAL", tuple(chips)))


def ultimax_bank():
    """An 8 KiB ROMH bank for Ultimax at $E000: reset at $E000 bumping $0400, IRQ and NMI
    vectors at $E010."""
    body = assemble({0xE000: ["INC $0400", "JMP $E000"], 0xE010: ["RTI"]})
    body = body.ljust(0x1FFA, b"\xff")
    return body + bytes([0x10, 0xE0, 0x00, 0xE0, 0x10, 0xE0])


def action_replay():
    """Action Replay: bank 0 loops on $0400 in 8K; its last page doubles as Ultimax ROMH, whose
    NMI vector enters $E100, which bumps $0401."""
    bank = bytearray(signed("INC $0400", "JMP $8009", fill=0))
    bank[0x100:0x106] = assemble({0xE100: ["INC $0401", "JMP $E100"]})
    bank[0x1FFA:0x2000] = bytes([0x00, 0xE1, 0x09, 0x80, 0x00, 0xE1])
    chips = (C.Chip(C.ROM, 0, 0x8000, bytes(bank)),) + tuple(
        C.Chip(C.ROM, n, 0x8000, bytes(0x2000)) for n in range(1, 4)
    )
    return C.write_crt(C.Cartridge(C.ACTION_REPLAY, 0, 1, "FREEZER", chips))


def border_tap():
    """The KERNAL's tape of a BASIC ``SYS`` line whose code increments $D020."""
    pulses = tape.kernal_tape(prg(0x0801, BASIC), b"BORDER", leader=4000, data_leader=1500)
    return tape.write_tap(pulses)


# Static


def test_an_8k_cartridge_is_bank_0_with_its_cbm80_entries():
    img = jh.load_bytes(normal(), name="n.crt")
    assert img.kind == "crt" and img.merged() == [(0x8000, 0xA000)]
    assert img.entries == {COLD: "reset", WARM: "nmi"}
    h = img.header
    assert (h["type"], h["mode"], h["exrom"], h["game"]) == ("normal", "8k", 0, 1)
    assert h["banks"] == {"roml0": "$8000-$9FFF"}
    assert media.cart_spaces(img) == {}


def test_a_16k_chip_splits_into_roml_and_romh():
    data = signed("JMP $A000").ljust(0x2000, b"\0") + assemble({0xA000: ["JMP $8009"]})
    img = jh.load_bytes(normal(data.ljust(0x4000, b"\0"), game=0), name="s.crt")
    assert img.header["mode"] == "16k"
    assert img.header["banks"] == {"roml0": "$8000-$9FFF", "romh0": "$A000-$BFFF"}
    assert img.mem[0xA000] == 0x4C


def test_ultimax_romh_sits_at_e000_with_the_6502_vectors():
    chips = (
        C.Chip(C.ROM, 0, 0x8000, bytes(0x2000)),
        C.Chip(C.RAM, 0, 0xDF00, b""),
        C.Chip(C.ROM, 0, 0xA000, ultimax_bank()),
        C.Chip(C.ROM, 1, 0xA000, ultimax_bank()),
    )
    img = jh.load_bytes(normal(exrom=1, game=0, chips=chips, hw=C.EASYFLASH), name="e.crt")
    assert img.header["mode"] == "ultimax"
    assert img.entries == {0xE010: "nmi", 0xE000: "reset"}
    assert img.header["banks"]["romh1"] == "$E000-$FFFF"
    spaces = media.cart_spaces(img)
    assert list(spaces) == ["romh1"]
    assert spaces["romh1"][0].entries[0xE000] == "reset"


def test_an_unsigned_bank_has_no_entries():
    img = jh.load_bytes(normal(bytes(0x2000)), name="u.crt")
    assert not img.entries


def test_a_damaged_crt_is_a_load_error():
    with pytest.raises(dejennings.LoadError, match="CRT"):
        jh.load_bytes(normal()[:0x4C], name="d.crt")


def test_info_reports_type_mode_and_banks(write):
    code, out, err = run_cli("info", write("md.crt", magic_desk()))
    assert code == 0, err
    head = out.splitlines()[:4]
    assert head == [
        "cartridge magic_desk (type 19) 'SWITCH'",
        "mode      8k (EXROM low, GAME high)",
        "bank      roml0  $8000-$9FFF  start",
        "bank      roml1  $8000-$9FFF",
    ]
    assert "; ==== roml1 (c64) ====" in out and "entry     $8009  reset" in out


def test_info_names_a_type_vagrant_moses_does_not_run(write):
    code, out, _ = run_cli("info", write("x.crt", normal(hw=99)))
    assert code == 0 and out.startswith("cartridge type 99 (type 99, not run by vagrant-moses)")


def test_info_json_carries_the_header(write):
    code, out, _ = run_cli("info", "--json", write("md.crt", magic_desk()))
    assert code == 0 and not out.startswith("cartridge")
    assert '"mode": "8k"' in out and '"roml1": "$8000-$9FFF"' in out


def test_each_bank_is_listed_in_its_own_space(write):
    code, out, err = run_cli("dis", write("md.crt", magic_desk()), "8009-8010")
    assert code == 0, err
    first, second = out.split("; ==== roml1 (c64) ====\n")
    assert first.startswith("; ==== c64 (c64) ====\n")
    assert "8009  A9 01     RESET: LDA #$01" in first
    assert "8009  A9 00     RESET: LDA #$00" in second


@pytest.mark.parametrize("pack", ["gz", "zip"])
def test_a_crt_inside_a_container(write, pack):
    data = magic_desk()
    if pack == "gz":
        path, extra = write("md.crt.gz", gz(data)), ()
    else:
        path = write("md.zip", zipped([("md.crt", data), ("x.prg", prg(0xC000, b"\x60"))]))
        extra = ("--file", "md.crt")
    code, out, err = run_cli("info", path, *extra)
    assert code == 0, err
    assert out.startswith("cartridge magic_desk") and "roml1" in out


def test_a_zip_lists_its_crt_whole_and_its_tapes_files(write):
    path = write("m.zip", zipped([("md.crt", magic_desk()), ("b.tap", border_tap())]))
    code, _, err = run_cli("info", path)
    assert code == 1 and "m.zip/md.crt\n  m.zip/b.tap/BORDER" in err
    with pytest.raises(dejennings.LoadError, match="m.zip/md.crt\n  m.zip/b.tap$"):
        jh.load(path, tapes=False)
    assert jh.load(path, file="b.tap", tapes=False).kind == media.TAP


@pytest.mark.parametrize(
    "argv",
    [
        ("dis", "--run", "{crt}"),
        ("dis", "--run", "--stages", "{crt}"),
        ("where", "{crt}", "00"),
        ("who-writes", "{crt}", "d020"),
    ],
)
def test_runs_refuse_a_cartridge(write, argv):
    paths = {"crt": write("md.crt", magic_desk())}
    code, out, err = run_cli(*(a.format(**paths) for a in argv))
    assert code == 1 and not out
    assert "awhbitahl#56" in err and "Traceback" not in err


def test_a_run_refuses_a_whole_tape():
    with pytest.raises(run.RunError, match="a run cannot take a tape yet"):
        run.runnable(jh.load_bytes(border_tap(), name="b.tap", tapes=False))


def two_files_tap():
    """A tape of two KERNAL files: BORDER, then a PRG at $C000."""
    first = tape.kernal_tape(prg(0x0801, BASIC), b"BORDER", leader=4000, data_leader=1500)
    second = tape.kernal_tape(prg(0xC000, b"\xee\x21\xd0\x60"), b"BG", data_leader=1500)
    return tape.write_tap(list(first) + list(second))


def test_a_tap_lists_and_picks_its_kernal_files(write):
    code, out, err = run_cli("dis", write("b.tap", border_tap()))
    assert code == 0, err
    assert "080D  EE 20 D0  SYS:   INC VIC_EXTCOL" in out
    assert jh.load(write("b.tap", border_tap())).header["file"] == "b.tap/BORDER"
    path = write("two.tap", two_files_tap())
    code, _, err = run_cli("dis", path)
    assert code == 1 and "two.tap holds 2 files" in err and "two.tap/BORDER\n  two.tap/BG" in err
    code, out, err = run_cli("dis", path, "--file", "BG")
    assert code == 0 and out.startswith("C000  EE ")
    img = jh.load(path, file="B*R")
    assert img.kind == "prg" and img.header["file"] == "two.tap/BORDER"


def test_a_tap_without_kernal_files_is_a_load_error():
    raw = tape.write_tap([400] * 6000)
    with pytest.raises(dejennings.LoadError, match="t.tap"):
        jh.load_bytes(raw, name="t.tap")


def test_a_tap_image_keeps_its_bytes_and_header():
    data = border_tap()
    img = jh.load_bytes(data, name="b.tap", tapes=False)
    assert img.kind == "tap" and img.tap == data and not img.merged()
    assert img.header["clock"] == "PAL" and img.header["pulses"] > 4000


def test_a_damaged_tap_is_a_load_error():
    with pytest.raises(dejennings.LoadError, match="TAP"):
        jh.load_bytes(tape.SIGNATURE + b"\x01", name="d.tap", tapes=False)


# Sessions


def session(data, name, **kw):
    return Session.from_image(jh.load_bytes(data, name=name, tapes=False), **kw)


def test_a_stub_session_refuses_a_cartridge():
    with pytest.raises(SessionError, match="real ROMs"):
        session(magic_desk(), "md.crt", stub=True)


def test_without_a_cartridge_or_tape_their_commands_error():
    img = jh.load_bytes(prg(0xC000, b"\xea\x60"), name="x.prg")
    s = Session.from_image(img.entry(0xC000, "entry"), stub=True)
    with pytest.raises(SessionError, match="no cartridge"):
        s.freeze()
    with pytest.raises(SessionError, match="no tape"):
        s.tape_key("play")
    assert s.step().bank is None


@needs_roms
def test_a_cartridge_session_starts_at_the_reset_and_runs_the_cartridge():
    s = session(magic_desk(), "md.crt")
    assert s.pc == 0xFCE2 and s.bank() == 0
    s.break_at(COLD)
    stop = s.cont()
    assert (stop.reason, stop.pc, stop.bank) == ("break", COLD, 0)
    assert s.peek(0x9FFF) == 0 and s.image()[0x800A] == 1


@needs_roms
def test_a_reverse_step_across_a_bank_switch_restores_the_bank():
    s = session(magic_desk(), "md.crt")
    s.run_to(COLD)
    stop = s.step(2)
    assert stop.bank == 1 and s.cart_state()["bank"] == 1 and s.peek(0x9FFF) == 1
    stop = s.back()
    assert stop.reason == "back" and stop.bank == 0 and s.peek(0x9FFF) == 0
    s.step(4)
    s.break_at(0x800E, "bank == 0")
    assert s.cont().bank == 0 and s.bank() == 0
    assert s.seek(s.cps.start).reason == "start" and s.bank() == 0


@needs_roms
def test_a_watch_on_roml_names_the_chip_and_bank():
    s = session(magic_desk(), "md.crt")
    s.watch(0x8004, 0x8008, kind="r")
    stop = s.cont()
    assert stop.reason == "watch" and stop.bank == 0
    assert stop.detail.startswith("$8008 read $30 roml by $")


@needs_roms
def test_freeze_takes_the_action_replay_into_its_nmi_handler():
    s = session(action_replay(), "ar.crt")
    s.run_to(COLD)
    s.step(10)
    s.freeze()
    s.run_to(0xE100, limit=1000)
    state = s.cart_state()
    assert s.pc == 0xE100 and state["mode"] == "ultimax" and state["nmi"]
    assert s.back(5).reason == "start"


@needs_roms
def test_freeze_without_a_freeze_button_errors():
    s = session(magic_desk(), "md.crt")
    with pytest.raises(SessionError, match="freeze"):
        s.freeze()


@needs_roms
def test_debug_transcript_on_a_cartridge(write):
    path = write("md.crt", magic_desk())
    code, out, err = run_cli("debug", path, "--do", "until 8009; step 2; cart; back; freeze")
    assert code == 1 and "no cartridge with a freeze button" in err
    assert "done (bank 0)\n  8009  A9 01     LDA #$01" in out
    assert "step (bank 1)\n  800E  EE 20 D0  INC $D020" in out
    assert "cart hw_type=19 bank=1 banks=2 mode=8k" in out
    assert "back (bank 0)" in out
    code, _, err = run_cli("debug", path, "--entry", "8009")
    assert code == 1 and "--entry" in err


@needs_roms
def test_a_kernal_tape_loads_and_runs_in_a_session(write):
    path = write("b.tap", border_tap())
    code, out, err = run_cli(
        "debug",
        path,
        "--keys",
        "0:LOAD\\rRUN\\r",
        "--do",
        "tape; run 100f; tape play; watch d020; run 1000f; tape; back; tape rewind",
    )
    assert code == 0, err
    assert "> tape\ntape stop at pulse 0 of " in out
    assert "> tape play\ntape play at pulse 0 of" in out
    assert "watch $D020 = $FF (was $FE) by $080D" in out
    assert "back\n  080D  EE 20 D0  INC $D020" in out
    assert out.rstrip().splitlines()[-1].startswith("tape stop at pulse 0 of")


@needs_roms
def test_tape_keys_and_their_errors():
    s = session(border_tap(), "b.tap")
    assert s.tape_state()["button"] == "stop"
    with pytest.raises(SessionError, match="no tape key"):
        s.tape_key("eject")
    with pytest.raises(SessionError, match="no cartridge"):
        s.cart_state()
    s.tape_key("play")
    assert s.tape_state()["button"] == "play"
    s.tape_key("stop")
    assert s.tape_state()["button"] == "stop"


@needs_roms
def test_the_tape_command_takes_one_key(write):
    code, _, err = run_cli("debug", write("b.tap", border_tap()), "--do", "tape play stop")
    assert code == 1 and "tape [play|stop|rewind]" in err
