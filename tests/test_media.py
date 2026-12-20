"""Cartridge and tape images: static CRT banks and their entries, the errors of runs and
listings that cannot take them, and debugger sessions with them attached. Every CRT and TAP
uses test assembly (vagrant-moses ``write_crt``, ``kernal_tape``)."""

import json

import dejennings
import pytest
from asm import assemble
from awhbitahl.trace import Facts
from conftest import BASIC, gz, prg, run_cli, sid, zipped
from vagrant_moses import cartridge as C
from vagrant_moses import roms, tape

import jennings_handler as jh
from jennings_handler import inputs, media, run
from jennings_handler.load import load_run
from jennings_handler.session import Session, SessionError

needs_roms = pytest.mark.skipif(not roms.roms_available(), reason="no real C64 ROMs")

COLD, WARM = 0x8009, 0x8100
SIGNED = [".word $8009", ".word $8100", ".byte $C3,$C2,$CD,$38,$30"]


def signed(*code, fill=0xFF):
    """A ROML bank: the CBM80 header, ``code`` at the cold start, ``RTI`` at the warm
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


def banked_code(blocks):
    """A ROML bank: the CBM80 header, ``RTI`` at the warm start and ``blocks``
    ``{org: statements}`` assembled over ``NOP``\\ s."""
    body = bytearray(b"\xea" * 0x2000)
    for org, lines in {0x8000: SIGNED, WARM: ["RTI"], **blocks}.items():
        code = assemble({org: lines})
        body[org - 0x8000 : org - 0x8000 + len(code)] = code
    return bytes(body)


def crossing():
    """Magic Desk whose bank 0 stores bank 1 to $DE00 at $800B, landing on bank 1's
    ``JMP $800B`` at $800E; bank 1's $800B jumps to $8020, which stores bank 0 and lands on
    bank 0's ``JMP $8009`` at $8025."""
    banks = (
        banked_code({0x8009: ["LDA #$01", "STA $DE00"], 0x8025: ["JMP $8009"]}),
        banked_code({0x800B: ["JMP $8020", "JMP $800B"], 0x8020: ["LDA #$00", "STA $DE00"]}),
    )
    chips = tuple(C.Chip(C.ROM, n, 0x8000, data) for n, data in enumerate(banks))
    return C.write_crt(C.Cartridge(C.MAGIC_DESK, 0, 1, "CROSS", chips))


def normal(data=None, exrom=0, game=1, chips=None, hw=C.NORMAL):
    chips = chips or (C.Chip(C.ROM, 0, 0x8000, data or signed("INC $D020", "JMP $8009")),)
    return C.write_crt(C.Cartridge(hw, exrom, game, "NORMAL", tuple(chips)))


def ultimax_bank():
    """A ROMH bank for Ultimax at $E000: reset at $E000 bumping $0400, IRQ and NMI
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


# Runs


def mapped(port, bank, exrom=True, game=False, ram=False):
    """A packed trace mapping (awhbitahl ``Facts.banks``, vagrant-moses ``cartridge.mapping``)."""
    return port | exrom << 3 | game << 4 | ram << 5 | 64 | bank << 7


def test_each_start_goes_to_the_bank_and_chip_it_ran_from():
    chips = tuple(C.Chip(C.ROM, n, 0x8000, signed("NOP").ljust(0x4000, b"\0")) for n in range(2))
    img = jh.load_bytes(normal(game=0, chips=chips, hw=C.EASYFLASH), name="b.crt")
    one, zero = mapped(7, 1, game=True), mapped(7, 0, game=True)
    banks = {
        0x8009: [one],
        0xA000: [mapped(6, 1, game=True)],
        0x8100: [mapped(6, 1, game=True)],
        0x8200: [zero],
        0x8300: [mapped(7, 1, game=True, ram=True)],
        0x8400: [mapped(7, 5, game=True)],
        0x9000: [mapped(7, 1), mapped(7, 0)],
        0xA100: [mapped(7, 1)],
    }
    facts = Facts(
        starts=sorted(banks) + [0x1000],
        banks=banks,
        edges=[(0x8009, 0xA000)],
        bank_edges=[(0x8009, one, 0xA000, mapped(6, 1, game=True))],
    )
    views, spaces = run.banked(img, facts)
    assert list(spaces) == ["roml1", "romh1"]
    assert {pc for pc, _ in views} == {0x1000, 0x8100, 0x8200, 0x8300, 0x8400, 0x9000, 0xA100}
    assert (0x9000, mapped(7, 0)) in views and (0x9000, mapped(7, 1)) not in views
    assert (0x1000, None) in views
    roml, romh = spaces["roml1"][1], spaces["romh1"][1]
    assert roml.executed == {0x8009, 0x9000} and roml.edges == {(0x8009, 0xA000)}
    assert romh.executed == {0xA000} and not romh.edges
    assert spaces["roml1"][0].mem[0x8009] == 0xEA


def test_a_banks_listing_takes_only_what_its_own_mappings_did():
    chips = tuple(C.Chip(C.ROM, n, 0x8000, signed("NOP")) for n in range(2))
    img = jh.load_bytes(normal(chips=chips, hw=C.MAGIC_DESK), name="m.crt")
    zero, one = mapped(7, 0), mapped(7, 1)
    facts = Facts(
        starts=[0x1000, 0x800B, 0x800E],
        banks={0x1000: [zero], 0x800B: [zero, one], 0x800E: [zero, one]},
        edges=[(0x800B, 0x800E), (0x800B, 0x1000), (0x800E, 0x1000)],
        fetches={0x800B: [0x8D, 0xEA], 0x800E: [0xEA]},
        accesses={(0x800B, True): [0xDE00, 0x0400]},
        bank_edges=[
            (0x800B, zero, 0x800E, one),
            (0x800B, one, 0x1000, one),
            (0x800E, zero, 0x1000, zero),
        ],
        bank_fetches={(0x800B, zero): [0x8D], (0x800B, one): [0xEA], (0x800E, zero): [0xEA]},
        bank_accesses={(0x800B, True, zero): [0xDE00], (0x800B, True, one): [0x0400]},
    )
    views, spaces = run.banked(img, facts)
    c64, bank = run.keyed(facts, views), spaces["roml1"][1]
    assert c64.edges == {(0x800B, 0x800E), (0x800E, 0x1000)}
    assert bank.edges == {(0x800B, 0x1000)}
    assert c64.fetches == {0x800B: {0x8D}, 0x800E: {0xEA}} and bank.fetches == {0x800B: {0xEA}}
    assert c64.accesses == {(0x800B, True): {0xDE00}}
    assert bank.accesses == {(0x800B, True): {0x0400}}
    assert c64.executed == {0x1000, 0x800B, 0x800E} and bank.executed == {0x800B, 0x800E}


def test_a_start_without_a_mapping_keeps_every_fact_of_its_own():
    facts = Facts(
        starts=[0x1000, 0x1003],
        edges=[(0x1000, 0x1003)],
        fetches={0x1000: [0x20]},
        accesses={(0x1003, False): [0x0400]},
        entries={0x1003: "irq"},
    )
    got = run.keyed(facts, {(0x1000, None), (0x1003, None)})
    assert got == run.oracle(facts)
    assert run.keyed(facts, {(0x1003, None)}).entry_kinds == {0x1003: "irq"}


@needs_roms
def test_a_cartridge_run_lists_each_bank_with_its_own_facts(write):
    path = write("md.crt", magic_desk())
    code, out, err = run_cli("dis", "--run", "--frames", "20", path, "8009-8014")
    assert code == 0, err
    assert err.startswith("run ended at $80")
    first, second = out.split("; ==== roml1 (c64) ====\n")
    assert "8009  A9 01     RESET: LDA #$01" in first
    assert "8009  A9 00     RESET: LDA #$00" in second
    for listing in (first, second):
        assert "STA $DE00  ; write $DE00 at line" in listing
    img = jh.load(path)
    got = run.stages(img, 20, end=True)
    staged, state = got[0], got[1]
    facts = run.joined(staged)
    views, spaces = run.banked(img, facts)
    pcs = {pc for pc, _ in views}
    loop = {0x8009, 0x800B, 0x800E, 0x8011}
    assert spaces["roml1"][1].executed == loop and loop < pcs
    assert 0xFCE2 in pcs and state.cart_state["hw_type"] == C.MAGIC_DESK
    assert run.settle(img, state).mem[0x800A] == 1


@needs_roms
def test_an_edge_crossing_banks_is_listed_in_the_bank_it_left(write):
    path = write("x.crt", crossing())
    img = jh.load(path)
    facts = run.joined(run.stages(img, 20))
    zero, one = (next(v for v in facts.banks[0x800B] if v >> 7 == n) for n in (0, 1))
    assert (0x800B, zero, 0x800E, one) in facts.bank_edges
    views, spaces = run.banked(img, facts)
    c64, bank = run.keyed(facts, views), spaces["roml1"][1]
    assert {e for e in c64.edges if e[0] == 0x800B} == {(0x800B, 0x800E)}
    assert {e for e in bank.edges if e[0] == 0x800B} == {(0x800B, 0x8020)}
    assert c64.accesses[0x800B, True] == {0xDE00} and (0x800B, True) not in bank.accesses
    assert c64.fetches[0x800B] == {0x8D} and bank.fetches[0x800B] == {0x4C}
    code, out, err = run_cli("dis", "--run", "--frames", "20", path, "8009-8025")
    assert code == 0, err
    first, second = out.split("; ==== roml1 (c64) ====\n")
    assert "800B  8D 00 DE         STA $DE00" in first and "800E  EA               NOP" in first
    assert "800B  4C 20 80  L800B: JMP L8020" in second
    assert "write $DE00 at line" in first
    assert "write $DE00 at line" not in next(r for r in second.splitlines() if r.startswith("800B"))
    assert "800E  4C 0B 80         JMP L800B" in second


@needs_roms
def test_beam_notes_are_keyed_by_the_bank_that_made_them(write):
    img = jh.load(write("x.crt", crossing()))
    facts = run.joined(run.stages(img, 20))
    views, spaces = run.banked(img, facts)
    roml1 = {(pc, v) for pc, vs in facts.banks.items() for v in vs if v >> 7 == 1}
    assert spaces["roml1"][1].executed == {pc for pc, _ in roml1}
    c64, bank = run.beams(facts, views), run.beams(facts, roml1)
    assert [n.split(" at ")[0] for n in c64[0x800B]] == ["write $DE00"]
    assert 0x800B not in bank and 0x8022 not in c64
    assert [n.split(" at ")[0] for n in bank[0x8022]] == ["write $DE00"]
    assert run.beams(facts)[0x800B] == c64[0x800B]
    assert run.beams(facts, {(pc, None) for pc in facts.starts}) == run.beams(facts)


@needs_roms
def test_a_cartridges_stages_list_bank_0_over_their_memory(write):
    code, out, err = run_cli(
        "dis", "--run", "--stages", "--frames", "20", write("md.crt", magic_desk())
    )
    assert code == 0, err
    stage, bank = out.split("; ==== roml1 (c64) ====\n")
    assert stage.startswith("; ==== stage0 (c64) ====\n")
    assert "8009  A9 01     RESET: LDA #$01" in stage and "8009  A9 00     RESET: LDA #$00" in bank


@needs_roms
def test_who_writes_sees_an_8k_cartridges_store(write):
    path = write("n.crt", normal())
    code, out, err = run_cli("who-writes", path, "d020", "--frames", "5", "--log", "--limit", "2")
    assert code == 0, err
    assert (
        out.splitlines()[-1].endswith("$D020  by $8009 (cpu, op $EE)")
        or "by $8009 (cpu, op $EE)" in out
    )
    code, out, err = run_cli("ask", path, "fact:executed:8009@observed", "--frames", "5")
    assert code == 0 and out.startswith("executed:8009@observed yes"), err


def test_a_run_refuses_a_cartridge_type_vagrant_moses_does_not_run(write):
    code, out, err = run_cli("dis", "--run", write("x.crt", normal(hw=99)))
    assert code == 1 and not out and "cartridge type 99" in err and "Traceback" not in err


def test_a_cartridge_or_tape_run_takes_no_entry(write):
    code, _, err = run_cli("where", write("md.crt", magic_desk()), "00", "--entry", "8009")
    assert code == 1 and "a cartridge runs from its reset" in err


@needs_roms
def test_sidtrace_runs_a_cartridge_from_its_reset_and_a_tape_from_ready(write):
    path = write("md.crt", magic_desk())
    code, out, err = run_cli("sidtrace", path, "--frames", "3", "--frame-pc", "8009", "--json")
    assert code == 0, err
    assert json.loads(out) == [[], [], []]
    code, _, err = run_cli("sidtrace", path, "--frames", "3")
    assert code == 2 and "reached 0 of 3 frames" in err
    tap = write("b.tap", border_tap())
    code, out, err = run_cli("sidtrace", tap, "--frames", "2", "--frame-pc", "e5cd", "--json")
    assert code == 0 and json.loads(out) == [[], []], err


def test_a_tapes_run_types_load_and_run_unless_given_keys():
    img = jh.load_bytes(border_tap(), name="b.tap", tapes=False)
    typed = run.run_inputs(img, [])
    assert typed == inputs.keys(run.TAPE_KEYS)
    joy = inputs.joy("5:2:fire")
    assert run.run_inputs(img, joy) == sorted(typed + joy, key=lambda e: e[0])
    assert run.run_inputs(img, inputs.keys("9:LOAD")) == inputs.keys("9:LOAD")
    assert run.run_inputs(jh.load_bytes(prg(0x0801, BASIC), name="b.prg"), []) == []


@needs_roms
def test_a_kernal_tapes_loaded_program_is_in_its_run(write):
    path = write("b.tap", border_tap())
    code, out, err = run_cli("dis", "--run", "--frames", "1000", path, "0801-0811")
    assert code == 0, err
    assert "observed data" in out.splitlines()[0]
    assert "\n080D  EE 20 D0         INC VIC_EXTCOL  ; read $D020 at line" in out
    assert "loaded at" not in out
    code, out, err = run_cli("where", path, "ee", "20", "d0", "--frames", "1000")
    assert code == 0, err
    assert out.splitlines()[:2] == [
        "cycle=0      cycle 2 pc $E5CF: none",
        "end          cycle 19656000 pc $E5CF: 1 at $080D",
    ]


def copying_tap():
    """The KERNAL's tape of a BASIC ``SYS`` line whose code copies the 16 bytes at $0900 to
    $C000."""
    code = assemble(
        {
            0x080D: ["LDX #$0F", "LDA $0900,X", "STA $C000,X", "DEX", "BPL $080F", "RTS"],
            0x0900: [".byte " + ",".join("$%02X" % (0x40 + k) for k in range(16))],
        }
    )
    body = prg(0x0801, BASIC[:12] + code)
    return tape.write_tap(tape.kernal_tape(body, b"COPY", leader=4000, data_leader=1500))


@needs_roms
def test_a_tape_runs_copies_are_the_programs_not_the_loaders(write):
    path = write("c.tap", copying_tap())
    facts = run.observe(load_run(path), 1500)
    assert len(facts.copies) > 1
    assert run.copies(facts) == [dejennings.Copy(0x0900, 0xC000, 16)]
    code, out, err = run_cli("dis", "--run", "--frames", "1500", path)
    assert code == 0, err
    row = next(line for line in out.splitlines() if line.startswith("C000  "))
    assert row.startswith("C000  40 41 42 43 44 45 46 47 48 49 4A 4B 4C 4D 4E 4F")
    assert row.endswith('; loaded at $0900; "@ABCDEFGHIJKLMNO"')
    assert [line[:4] for line in out.splitlines() if "; loaded at $" in line] == ["C000"]


@needs_roms
def test_a_tape_run_given_keys_types_only_those(write):
    path = write("b.tap", border_tap())
    code, out, err = run_cli(
        "where", path, "ee", "20", "d0", "--frames", "1000", "--keys", "0:LOAD\\r"
    )
    assert code == 0, err
    assert out.splitlines()[1].endswith(": 1 at $080D")
    code, out, err = run_cli(
        "who-writes", path, "d020", "--frames", "1000", "--log", "--keys", "0:LOAD\\r"
    )
    assert code == 0 and "by $080D" not in out, err


@needs_roms
def test_a_file_picked_from_a_tape_runs_as_a_prg(write):
    path = write("b.tap", border_tap())
    img = load_run(path, file="BORDER")
    assert img.kind == "prg" and run.entry(img) == 0x080D
    assert load_run(path).kind == media.TAP
    with pytest.raises(dejennings.LoadError):
        load_run(path, file="NONE")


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
    assert s.m.reset_pending and s.pc == 0xFCE2 and s.bank() == 0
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
    end, digest = s.cycle, s.m.digest()
    assert s.back(5).reason == "back" and not s.cart_state()["nmi"]
    s.seek(end)
    assert s.m.digest() == digest


@needs_roms
@needs_roms
def test_a_runs_freeze_enters_the_action_replays_nmi_handler(write):
    path = write("ar.crt", action_replay())
    img = jh.load(path)
    plain = run.joined(run.stages(img, 20))
    assert 0xE100 not in plain.starts and not plain.entries
    got = run.stages(img, 20, inputs=inputs.freeze("10"), end=True)
    staged, state = got[0], got[1]
    frozen = run.joined(staged)
    assert frozen.entries == {0xE100: "nmi"} and {0xE100, 0xE103} <= set(frozen.starts)
    assert frozen.accesses[0xE100, True] == [0x0401] and state.ram[0x0401]
    assert state.cart_state["mode"] == "ultimax"
    views, spaces = run.banked(img, frozen)
    assert 0xE100 not in run.keyed(frozen, views).entries
    alias, oracle = spaces["romh0_e000"]
    assert alias.mem[0xE100] == img.mem[0x8100] == 0xEE
    assert oracle.entry_kinds == {0xE100: "nmi"}
    assert oracle.accesses[0xE100, True] == {0x401}
    assert (0xE103, 0xE100) in oracle.edges
    for opts in ((), ("--stages",)):
        code, out, err = run_cli("dis", "--run", "--frames", "20", path, "--freeze", "10", *opts)
        assert code == 0 and "run ended at $E1" in err, err
        main, bank = out.split("; ==== romh0_e000 (c64) ====")
        assert "NMI_E100" not in main and "INC $0400" in main
        row = next(r for r in bank.splitlines() if r.startswith("E100"))
        assert "NMI_E100" in row and "INC $0401" in row and "line " in row


def test_freeze_in_a_run_needs_a_cartridge(write):
    code, out, err = run_cli("dis", "--run", write("b.prg", prg(0x0801, BASIC)), "--freeze", "2")
    assert code == 1 and not out and "--freeze needs a cartridge" in err
    with pytest.raises(run.RunError, match="--freeze needs a cartridge"):
        run.observe(jh.sid_image(sid()), 1, inputs=inputs.freeze("0"))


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


def test_same_io_site_has_only_the_current_chips_raster_positions():
    img = jh.load_bytes(magic_desk(), name="m.crt")
    zero, one, also_one = mapped(7, 0), mapped(7, 1), mapped(3, 1)
    pc, irq = 0x800B, 0x8100
    io = (pc, 0xD020, "write")
    facts = Facts(
        starts=[pc, irq, 0x1000],
        banks={pc: [zero, one, also_one], irq: [zero, one]},
        io_beams={io: [[20, 1], [30, 2]]},
        bank_io_beams={
            (*io, zero): [[20, 1]],
            (*io, one): [[30, 2]],
            (*io, also_one): [[30, 2], [25, 3]],
        },
        entry_beams={0x1000: [[99, 4]]},
        bank_entry_beams={(irq, zero): [[10, 5]], (irq, one): [[50, 6]]},
    )
    notes = {}
    run.banked(img, facts, notes)
    assert notes["c64"] == {
        pc: ["write $D020 at line 20 cycle 1"],
        irq: ["line 10 cycle 5"],
        0x1000: ["line 99 cycle 4"],
    }
    assert notes["roml1"] == {
        pc: ["write $D020 at line 25 cycle 3, line 30 cycle 2"],
        irq: ["line 50 cycle 6"],
    }


@needs_roms
def test_tape_history_replays_after_eviction_and_branches():
    s = session(border_tap(), "b.tap", interval=30, keep=1, inputs=inputs.restore("1"))
    s.step(5)
    here = s.cycle
    s.tape_key("play")
    s.tape_seek(42)
    s.step(12)
    playing = s.cycle
    s.tape_key("rewind")
    s.step(12)
    end, digest = s.cycle, s.m.digest()
    assert s.cps.saved[1].cycle > playing
    s.seek(s.cps.start)
    s.seek(playing)
    assert s.tape_state()["position"] == 42 and s.tape_state()["button"] == "play"
    s.seek(end)
    assert s.m.digest() == digest
    s.seek(here)
    s.tape_seek(100)
    s.seek(end)
    assert s.tape_state()["position"] == 100 and s.tape_state()["button"] == "stop"
    assert [e[1] for e in s.m.inputs] == ["restore", "restore"]
    branched = s.m.digest()
    s.seek(s.cps.start)
    s.seek(end)
    assert s.m.digest() == branched


@needs_roms
def test_tape_seek_command(write):
    path = write("b.tap", border_tap())
    code, out, _ = run_cli("debug", path, "--do", "tape play; tape seek 45")
    assert code == 0 and "tape play at pulse 45 " in out
    for arg, message in (("-1", "out of range"), ("x", "bad tape pulse")):
        code, _, err = run_cli("debug", path, "--do", "tape seek " + arg)
        assert code == 1 and message in err
