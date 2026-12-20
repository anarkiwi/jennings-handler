"""The copy-protection acceptance programs (docs/acceptance.md) through the app. A test a gap
still blocks is a strict expected failure naming the gap (docs/gaps.md)."""

import contextlib
import functools
import io
import json

import c64prot
import dejennings
import pytest
from conftest import d64, d81, imd_image, kryoflux_streams, run_cli, scp_image
from vagrant_moses import roms

import jennings_handler as jh
from jennings_handler import drives, inputs, run
from jennings_handler.cli import main

pytestmark = pytest.mark.skipif(not roms.roms_available(), reason="no real C64 ROMs")
needs_drive_roms = pytest.mark.skipif(
    not roms.roms_available(roms.DRIVE_ROMS), reason="no drive DOS ROMs"
)
needs_exomizer = pytest.mark.skipif(
    c64prot.exomizer() is None, reason="no exomizer (docker/Dockerfile builds it)"
)
#: Frames the exomizer SFX needs to decrunch, RUN its BASIC line and reach the payload's IRQ.
EXO_FRAMES = 100
FRAMES = 20
#: Frames the t2 program needs to reach its status store with a 1581 in drive 8.
FRAMES_1581 = 40
#: Frames the inputs program runs, and the frame its inputs arrive at.
INPUT_FRAMES, AT = 30, 5
ROM_RANGES = ((0xA000, 0xBFFF), (0xE000, 0xFFFF))


def gap(gid, why):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason="%s: %s" % (gid, why))


@pytest.fixture(scope="module", name="progs")
def fixture_progs(tmp_path_factory):
    """``{name: path}`` of the built acceptance programs."""
    tmp = tmp_path_factory.mktemp("c64prot")
    built = {
        "t1_xor": c64prot.t1_xor()[0],
        "t2_iec": c64prot.t2_iec()[0],
        "t3_tricks": c64prot.t3_tricks()[0],
        "t4_raster": c64prot.t4_raster()[0],
        "jam": c64prot.assemble("jam.a")[0],
        "inputs": c64prot.assemble("inputs.a")[0],
        "drive_mw": c64prot.drive_mw()[0],
    }
    built["t2_disk"] = d64([("T2", built["t2_iec"])])
    built["mw_disk"] = d64([("MW", built["drive_mw"])])
    if c64prot.exomizer():
        built["t1_exo"] = c64prot.sfx(built["t1_xor"], tmp)
    paths = {}
    for name, data in built.items():
        paths[name] = tmp / (name + (".d64" if name.endswith("disk") else ".prg"))
        paths[name].write_bytes(data)
    paths["t2_scp"] = tmp / "t2.scp"
    paths["t2_scp"].write_bytes(scp_image(built["t2_disk"]))
    paths["t2_imd"] = tmp / "t2.imd"
    paths["t2_imd"].write_bytes(imd_image(d81([("T2", built["t2_iec"])])))
    paths["t2_kryoflux"] = tmp / "t2_kryoflux"
    paths["t2_kryoflux"].mkdir()
    for name, data in kryoflux_streams(built["t2_disk"]).items():
        (paths["t2_kryoflux"] / name).write_bytes(data)
    return {k: str(v) for k, v in paths.items()}


#: :func:`conftest.run_cli`, each command line run once.
cli = functools.cache(run_cli)


@functools.cache
def observed(path, frames=FRAMES):
    return run.observe(jh.load(path), frames)


def listing(path, *opts, frames=FRAMES):
    code, out, _ = cli("dis", path, "--run", "--frames", str(frames), *opts)
    assert code == 0
    return out


def row(text, addr):
    """The listing row at ``addr``, or ``""``."""
    head = "%04X " % addr
    return next((line for line in text.splitlines() if line.startswith(head)), "")


def insn(text, addr):
    """The instruction of the listing row at ``addr``, without its label and comment."""
    return row(text, addr)[23:].split(";")[0].strip()


def sections(text):
    """``{key: text}`` of each ``; ==== key (space) ====`` section of a listing."""
    out, key = {}, None
    for line in text.splitlines():
        if line.startswith("; ==== "):
            key = line.split()[2]
            out[key] = ""
        elif key is not None:
            out[key] += line + "\n"
    return out


def info(path, *opts):
    code, out, err = cli("info", path, "--json", *opts)
    assert code == 0
    return json.loads(out), err


T1 = [
    pytest.param("t1_xor", FRAMES, id="xor"),
    pytest.param("t1_exo", EXO_FRAMES, id="exo", marks=needs_exomizer),
]


@pytest.mark.parametrize("name,frames", T1)
def test_t1_run_decrypts_the_payload_and_takes_its_irq(progs, name, frames):
    facts = observed(progs[name], frames)
    sym = c64prot.t1_xor()[1]
    assert {sym["pay"], sym["loop"], sym["irq"]} <= set(facts.starts)
    assert facts.writes[sym["pay"]] == [0xA9]
    assert facts.accesses[(sym["irq"], True)] == [0xD020]


@pytest.mark.parametrize("name,frames", T1)
def test_t1_payload_listed_decoded_at_its_run_address(progs, name, frames):
    got = row(listing(progs[name], frames=frames), 0xC000)
    assert got.startswith("C000  A9 25") and "LDA #$25" in got


@needs_exomizer
def test_t1_exo_decrypt_stage_listed_as_its_own_generation(progs):
    got = row(listing(progs["t1_exo"], frames=EXO_FRAMES), 0x080D)
    assert got.startswith("080D  78") and "SEI" in got and "forms" not in got


@needs_exomizer
def test_t1_exo_stages_list_the_decrypt_stage_at_its_cut(progs):
    got = sections(listing(progs["t1_exo"], "--stages", frames=EXO_FRAMES))
    cut = [k for k, text in got.items() if "STAGE:" in row(text, 0x080D)]
    assert len(cut) == 1 and cut[0] != "stage0"
    assert "SEI" in row(got[cut[0]], 0x080D) and "forms" not in row(got[cut[0]], 0x080D)
    assert row(got["stage0"], 0x080D).startswith("080D  BA")


def test_observed_question_on_decrypted_code(progs):
    status, out, _ = cli(
        "ask", progs["t1_xor"], "fact:executed:C000@observed", "--frames", str(FRAMES)
    )
    assert status == 0 and "yes" in out


def test_rom_code_is_named_not_listed_as_brk(progs):
    got, _ = info(progs["t1_xor"], "--run", "--frames", str(FRAMES))
    assert got["rom"]["$FF48"] == "PULS" and "$EA81" in got["rom"]
    rows = [r for r in listing(progs["t1_xor"]).splitlines() if r[:4].strip()]
    in_rom = [r for r in rows if any(lo <= int(r[:4], 16) <= hi for lo, hi in ROM_RANGES)]
    assert not in_rom


def test_rom_code_listed_from_verified_roms(progs):
    got = listing(progs["t1_xor"], "--roms")
    assert row(got, 0xFF48).startswith("FF48  48") and "PHA" in row(got, 0xFF48)
    assert "BRK" not in row(got, 0xEA81)


def test_t2_open_without_a_drive_reports_device_not_present(progs):
    facts = observed(progs["t2_iec"])
    assert facts.writes[0xC100] == [0x80]
    assert facts.writes[0xC102] == [0xAA]


@needs_drive_roms
def test_t2_open_from_a_disk_image_finds_its_drive(progs):
    img = jh.load(progs["t2_disk"])
    facts = run.observe(img, FRAMES, drives=drives.chosen(img))
    assert facts.writes[0xC102] == [0xAA]
    assert facts.writes[0xC100] == [0x00]


def st_writes(path, *opts, frames=FRAMES):
    """The ``who-writes`` log lines of the ``ST`` the t2 program stores at ``$C100``."""
    code, out, err = cli("who-writes", path, "C100", "--log", "--frames", str(frames), *opts)
    assert code == 0, err
    return [line.split("  ")[2] for line in out.splitlines() if line.startswith("cycle")]


@needs_drive_roms
@pytest.mark.parametrize(
    "name,opts,st",
    [
        pytest.param("t2_disk", (), "$FF -> $00", id="disk-default"),
        pytest.param("t2_disk", ("--no-drive",), "$FF -> $80", id="disk-no-drive"),
        pytest.param("t2_iec", ("--drive", "8:1541"), "$FF -> $00", id="prg-empty-drive"),
        pytest.param("t2_disk", ("--drive", "9:1571"), "$FF -> $00", id="disk-and-unit-9"),
        pytest.param("t2_disk", ("--drive", "8:1571"), "$FF -> $00", id="disk-overridden"),
        pytest.param("t2_scp", (), "$FF -> $00", id="scp"),
        pytest.param("t2_kryoflux", (), "$FF -> $00", id="kryoflux"),
        pytest.param("t2_scp", ("--no-drive",), "$FF -> $80", id="scp-no-drive"),
    ],
)
def test_t2_status_follows_the_drives_on_the_bus(progs, name, opts, st):
    assert st_writes(progs[name], *opts) == [st]


@needs_drive_roms
def test_t2_status_from_an_imd_in_its_1581(progs):
    assert st_writes(progs["t2_imd"], frames=FRAMES_1581) == ["$FF -> $00"]


@needs_drive_roms
def test_t2_a_dump_in_a_drive_spec_answers(progs):
    spec = "8:1541:" + progs["t2_scp"]
    assert st_writes(progs["t2_iec"], "--drive", spec) == ["$FF -> $00"]


@needs_drive_roms
def test_t2_where_finds_the_status_a_disk_image_drive_gives(progs):
    code, out, _ = cli("where", progs["t2_disk"], "00", "F0", "AA", "--at", "end")
    assert code == 0 and "$C100" in out
    code, out, _ = cli("where", progs["t2_disk"], "00", "F0", "AA", "--at", "end", "--no-drive")
    assert code == 0 and "$C100" not in out


@needs_drive_roms
@pytest.mark.parametrize(
    "opts,state",
    [
        pytest.param((), "X=$00", id="drive"),
        pytest.param(("--no-drive",), "X=$03", id="no-drive"),
    ],
)
def test_t2_run_from_a_disk_image_ends_with_its_drive(progs, opts, state):
    for name in ("t2_disk", "t2_scp"):
        for more in ((), ("--stages",)):
            code, _, err = cli("dis", progs[name], "--run", "--frames", str(FRAMES), *opts, *more)
            assert code == 0 and state in err.splitlines()[-1]


@needs_drive_roms
@pytest.mark.parametrize(
    "spec,why",
    [
        pytest.param(("8:1581:%s",), "MfmDisk", id="model-refuses-the-disk"),
        pytest.param(("9:1541", "9:1571"), "9", id="unit-twice"),
    ],
)
def test_t2_drives_the_library_refuses_are_run_errors(progs, spec, why):
    opts = [o for s in spec for o in ("--drive", s.replace("%s", progs["t2_disk"]))]
    code, _, err = cli("who-writes", progs["t2_iec"], "C100", *opts)
    assert code == 1 and "error: --run:" in err and why in err


def debug_lines(path, *opts):
    code, out, err = cli("debug", path, *opts, "--do", "until 082F; mem C100 1; back 2; regs")
    assert code == 0, err
    return out


@needs_drive_roms
@pytest.mark.parametrize(
    "name,opts,st",
    [
        pytest.param("t2_disk", (), "00", id="drive"),
        pytest.param("t2_disk", ("--no-drive",), "80", id="no-drive"),
        pytest.param("t2_kryoflux", (), "00", id="kryoflux"),
    ],
)
def test_t2_debug_session_has_the_disk_image_drive_and_steps_back(progs, name, opts, st):
    out = debug_lines(progs[name], *opts)
    assert "cpu C100  %s" % st in out
    assert "\n  082A  8D 00 C1" in out.split("> back 2")[1]


@needs_drive_roms
def test_t2_debug_refuses_a_drive_the_library_refuses(progs):
    code, _, err = cli("debug", progs["t2_iec"], "--drive", "8:1581:" + progs["t2_disk"])
    assert code == 1 and "drives:" in err


@needs_drive_roms
def test_drive_mw_code_runs_in_drive_8(progs):
    img = jh.load(progs["mw_disk"])
    facts = run.observe(img, FRAMES, drives=drives.chosen(img))
    sym, drive = c64prot.drive_mw()[1], facts.drives[8]
    code = sym["dcode"]
    store = code + sym["dstore"] - sym["dbody"]
    assert {code, store, code + sym["dlen"] - 1} <= set(drive.starts)
    assert drive.accesses[(store, True)] == [sym["dmark"]]
    assert sym["dmval"] in drive.writes[sym["dmark"]]
    assert facts.writes[0xC100] == [0xAA]


def drive_rows(text, sym):
    """The rows of the uploaded drive code and its marker in ``text``'s drive 8 listing."""
    got = sections(text)
    code = sym["dcode"]
    store = code + sym["dstore"] - sym["dbody"]
    return [row(got["drive8"], a) for a in (code, store, code + sym["dlen"] - 1, sym["dmark"])]


@needs_drive_roms
@pytest.mark.parametrize("more", [(), ("--stages",)], ids=["end", "stages"])
def test_drive_mw_code_listed_in_the_drive_space(progs, more):
    sym = c64prot.drive_mw()[1]
    lda, sta, rts, mark = drive_rows(listing(progs["mw_disk"], *more), sym)
    assert lda.startswith("0500  A9 5A ") and lda.endswith("LDA #$5A")
    assert sta.startswith("0502  8D 10 05 ") and sta.endswith("STA D0510")
    assert rts.startswith("0505  60 ") and "RTS" in rts
    assert mark.startswith("0510  5A ") and "D0510:" in mark


@needs_drive_roms
def test_drive_that_ran_only_its_dos_lists_no_extra_space(progs):
    img = jh.load(progs["t2_disk"])
    assert run.observe(img, FRAMES, drives=drives.chosen(img)).drives[8].starts
    got = listing(progs["t2_disk"])
    assert "; ==== " not in got and row(got, 0x080D)


def test_t3_run_executes_copied_under_io_and_decrypted_code(progs):
    facts = observed(progs["t3_tricks"])
    assert {0x0400, 0xD000, c64prot.t3_tricks()[1]["enc"]} <= set(facts.starts)
    assert {a: facts.writes[a] for a in range(0xC104, 0xC108)} == {
        0xC104: [0xAA],
        0xC105: [0x01],
        0xC106: [0x02],
        0xC107: [0x03],
    }


def test_t3_illegal_opcodes_and_ram_under_io(progs):
    got = listing(progs["t3_tricks"])
    expect = {
        0x084F: "LAX $C100",
        0x0852: "SAX $C101",
        0x0855: "DCP $C102",
        0x0858: "ANC #$0F",
        0x0828: "STA DD000,X",
    }
    assert {a: insn(got, a) for a in expect} == expect


def test_t3_declared_copies_list_code_at_its_run_address(progs):
    got = listing(progs["t3_tricks"], "--copy", "0866:0400+9", "--copy", "086F:D000+6")
    assert "INC VIC_EXTCOL" in row(got, 0x0400) and "loaded at $0866" in row(got, 0x0400)
    assert "LDA #$02" in row(got, 0xD000) and "loaded at $086F" in row(got, 0xD000)


def test_t3_copied_code_decoded_at_its_run_address(progs):
    got = listing(progs["t3_tricks"])
    assert "INC VIC_EXTCOL" in row(got, 0x0400) and "LDA #$02" in row(got, 0xD000)


def test_t3_copy_sources_linked_from_the_run(progs):
    got = listing(progs["t3_tricks"])
    assert "loaded at $0866" in row(got, 0x0400) and "loaded at $086F" in row(got, 0xD000)


def test_t3_decrypted_block_listed_decrypted(progs):
    enc = c64prot.t3_tricks()[1]["enc"]
    assert "LDA #$03" in row(listing(progs["t3_tricks"]), enc)


@pytest.mark.parametrize(
    "opts",
    [
        pytest.param((), id="static"),
        pytest.param(("--run", "--frames", str(FRAMES)), id="run"),
    ],
)
def test_t5_entries_name_the_vector_handlers_irq_and_nmi(progs, opts):
    got, _ = info(progs["t4_raster"], *opts)
    sym = c64prot.t4_raster()[1]
    want = {sym["irq1"]: "irq", sym["irq2"]: "irq", sym["nmi"]: "nmi"}
    assert {a: got["entries"]["$%04X" % a] for a in want} == want


def test_t5_run_takes_both_irqs_the_stabiliser_and_the_nmi(progs):
    facts = observed(progs["t4_raster"])
    sym = c64prot.t4_raster()[1]
    assert {sym["irq1"], sym["irq2"], sym["nmi"]} <= set(facts.starts)
    code, out, _ = cli("xref", progs["t4_raster"], "--io", "--run", "--frames", str(FRAMES))
    lines = {" ".join(line.split()) for line in out.splitlines()}
    assert code == 0
    assert {
        "D012 08A6 read VIC_RASTER fact",
        "D020 08CF rmw VIC_EXTCOL fact",
        "DD0D 08D2 read CIA2_ICR fact",
    } <= lines


@pytest.mark.parametrize("opts", [(), ("--stages",)], ids=["run", "stages"])
def test_t5_run_notes_the_beam_each_handler_is_entered_at(progs, opts):
    got, err = info(progs["t4_raster"], "--run", "--frames", str(FRAMES), *opts)
    sym = c64prot.t4_raster()[1]
    notes = {a: got["notes"].get("$%04X" % sym[a], [""])[0] for a in ("irq1", "irq2", "nmi")}
    assert notes["irq1"].startswith("line 48 cycle ")
    assert notes["irq2"].startswith("line 49 cycle ")
    assert notes["nmi"].startswith("line ") and notes["nmi"].endswith(" more")
    assert "line 48 cycle " not in err
    code, out, _ = cli("info", progs["t4_raster"], "--run", "--frames", str(FRAMES), *opts)
    lines = {line.split(";")[0].split()[1]: line for line in out.splitlines() if " ; " in line}
    assert code == 0 and lines["$%04X" % sym["irq1"]].startswith("entry")
    assert "irq  ; line 48 cycle " in lines["$%04X" % sym["irq1"]]


def test_t5_stages_name_the_handlers_irq_and_nmi_on_their_rows(progs):
    sym = c64prot.t4_raster()[1]
    got = listing(progs["t4_raster"], "--stages")
    want = {"irq1": "IRQ_%04X:", "irq2": "IRQ_%04X:", "nmi": "NMI_%04X:"}
    for name, label in want.items():
        line = row(got, sym[name])
        assert label % sym[name] in line and " ; line " in line
    kinds = dejennings.end_facts(run.stages(jh.load(progs["t4_raster"]), FRAMES)).entry_kinds
    assert {kinds.get(sym[a]) for a in ("irq1", "irq2")} == {"irq"} and kinds[sym["nmi"]] == "nmi"


def test_t5_linear_run_names_the_handlers_from_the_run(progs):
    sym = c64prot.t4_raster()[1]
    got = listing(progs["t4_raster"], "--linear")
    assert "IRQ_%04X:" % sym["irq1"] in row(got, sym["irq1"])
    assert "NMI_%04X:" % sym["nmi"] in row(got, sym["nmi"])


def test_t3_where_finds_the_decrypted_block_only_after_its_stage(progs):
    enc = c64prot.t3_tricks()[1]["enc"]
    code, out, _ = cli(
        "where", progs["t3_tricks"], "A9", "03", "--frames", str(FRAMES), "--at", "stage=2"
    )
    before = out.splitlines()[0]
    code3, out3, _ = cli(
        "where", progs["t3_tricks"], "A9", "03", "--frames", str(FRAMES), "--at", "stage=3"
    )
    assert code == code3 == 0
    assert "$%04X" % enc not in before and "$%04X" % enc in out3.splitlines()[0]


def test_t3_who_writes_the_screen_copy(progs):
    code, out, _ = cli("who-writes", progs["t3_tricks"], "0400", "--frames", str(FRAMES))
    assert code == 0 and out.startswith("$0400  by $") and "(cpu, op $9D)" in out


def test_t3_stages_list_each_generation_from_its_cut(progs):
    enc = c64prot.t3_tricks()[1]["enc"]
    got = sections(listing(progs["t3_tricks"], "--stages"))
    assert list(got) == ["stage0", "stage1", "stage2", "stage3"]
    assert "STAGE: INC VIC_EXTCOL" in row(got["stage1"], 0x0400)
    assert "STAGE: LDA #$02" in row(got["stage2"], 0xD000)
    assert "STAGE: LDA #$03" in row(got["stage3"], enc)
    assert "LDA #$03" not in row(got["stage0"], enc)


def test_jam_ends_the_run_at_the_jam(progs):
    facts = observed(progs["jam"])
    assert max(s for s in facts.starts if s < 0xA000) == 0x0812
    assert facts.writes[0xC100] == [0x01] and 0xC101 not in facts.writes
    got = listing(progs["jam"])
    assert "JAM" in row(got, 0x0812) and ".byte" in row(got, 0x0813)


def test_jam_is_reported_with_its_pc(progs):
    _, err = info(progs["jam"], "--run", "--frames", str(FRAMES))
    assert "jam" in err.lower() and "$0812" in err


def marked(out):
    """The bytes a ``who-writes`` of the markers shows written."""
    return {line.split()[0] for line in out.splitlines() if " by $" in line}


@pytest.mark.parametrize(
    "opts, want",
    [
        ((), set()),
        (("--keys", "%d:A" % AT), {"$C000"}),
        (("--joy", "%d:2:fire" % AT), {"$C001"}),
        (("--joy", "%d:2:fire" % AT, "--joy", "%d:2:" % AT), set()),
        (("--restore", str(AT)), {"$C002"}),
    ],
    ids=["none", "keys", "joy", "joy-released", "restore"],
)
def test_inputs_reach_the_program_only_when_given(progs, opts, want):
    code, out, err = cli(
        "who-writes", progs["inputs"], "C000-C002", "--frames", str(INPUT_FRAMES), *opts
    )
    assert code == 0, err
    assert marked(out) == want


def test_keys_are_typed_through_getin_in_order_and_found_by_where(progs):
    facts = run.observe(jh.load(progs["inputs"]), INPUT_FRAMES, inputs=inputs.keys("5:AB\\r"))
    assert facts.writes[0xC000] == sorted(b"AB\r")
    assert 0xC000 not in observed(progs["inputs"], INPUT_FRAMES).writes
    code, out, _ = cli(
        "where", progs["inputs"], "42", "--keys", "%d:AB" % AT, "--frames", str(INPUT_FRAMES)
    )
    assert code == 0 and "$C000" in out.splitlines()[1] and "$C000" not in out.splitlines()[0]


@pytest.mark.parametrize("opts", [(), ("--stages",)], ids=["run", "stages"])
def test_restore_runs_the_nmi_handler_in_the_listing(progs, opts):
    nmi = c64prot.assemble("inputs.a")[1]["nmi"]
    with_restore = listing(progs["inputs"], "--restore", str(AT), *opts, frames=INPUT_FRAMES)
    assert "INC $C002" in row(with_restore, nmi)
    facts = observed(progs["inputs"], INPUT_FRAMES)
    assert nmi not in facts.starts


def test_debug_schedules_the_inputs_from_the_sessions_start(progs):
    argv = ["debug", progs["inputs"], "--frames", str(INPUT_FRAMES), "--do", "watch c001; run"]
    code, out, err = cli(*argv, "--joy", "%d:2:fire" % AT)
    assert code == 0, err
    assert "watch $C001 = $00 (was $FF) by $" in out
    code, out, err = cli(*argv)
    assert code == 0 and "watch $C001" not in out.split("> run")[1] and "limit" in out


@pytest.mark.parametrize(
    "argv, why",
    [
        (("dis", "{}", "--keys", "5:A"), "--keys, --joy, --restore or --freeze needs --run"),
        (("dis", "{}", "--run", "--joy", "5:3:fire"), "argument --joy: joystick port must be"),
        (("where", "{}", "41", "--keys", "5"), "argument --keys: not FRAME:TEXT"),
        (("debug", "{}", "--restore", "soon"), "argument --restore: not a frame"),
    ],
)
def test_malformed_inputs_are_clean_errors(progs, argv, why):
    argv = [a.format(progs["inputs"]) for a in argv]
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = main(argv)
        except SystemExit as e:
            code = e.code
    assert code and why in err.getvalue() and "Traceback" not in err.getvalue()


def test_t5_io_accesses_note_their_beams_on_the_rows(progs):
    sym = c64prot.t4_raster()[1]
    got = listing(progs["t4_raster"])
    inc, asl = sym["irq1"] + 13, sym["irq1"] + 16
    assert "INC VIC_RASTER" in row(got, inc) and "ASL VIC_VICIRQ" in row(got, asl)
    assert "; read $D012 at line 48 cycle " in row(got, inc)
    assert "; write $D012 at line 48 cycle " in row(got, inc)
    assert "; read $D019 at line 48 cycle " in row(got, asl)
    assert "write $D019 at line 48 cycle " in row(got, asl)
    assert "IRQ_%04X:PHA  ; line 48 cycle " % sym["irq1"] in row(got, sym["irq1"])


def test_inputs_the_library_refuses_are_run_errors(progs):
    img = jh.load(progs["inputs"])
    with pytest.raises(run.RunError, match="--run: "):
        run.observe(img, INPUT_FRAMES, inputs=[(-1, "restore", True)])
