"""Native init and port-selected play through the public commands."""

from dataclasses import replace
import json
import pytest
from deity_informant_evidence import facts
from jennings import acme
from conftest import run_cli, sid
from tools import check_banked
from jennings_handler import ask, mapped, proof, reduce, sid_image, run, snapshot, workers


def test_raster_init(tmp_path, write):
    body = bytes.fromhex("85fb a9fc cd12d0 d0fb ad1bd4 85fc 60 a5fb 8d00d4 60")
    raw = sid(image=body, play=0x100F, songs=2)
    path = write("raster.sid", raw)
    states, play = proof.starts(sid_image(raw), [2, 1])
    assert play == 0x100F
    assert [s.memory[0xFB] for s in states] == [0, 1]
    for state in states:
        assert {0xFB, 0xFC} <= set(state.stored)
        assert (0xD012, 0xFC, False) in state.io
        assert (0xD41B, state.memory[0xFC], False) in state.io
    status, out, err = run_cli("why", path, "pc:100F", "--frames", "2")
    assert status == 0 and "executed $100F" in out, err
    assert ask.main([path, "fact:load:100F:FB"], "ask") == 0
    dest = str(tmp_path / "raster")
    status, _, err = run_cli("dis", path, "--run", "--synth", "--save", dest, "--frames", "2")
    assert status == 0, err
    assert "song state" in run_cli("why", dest, "pc:100F")[1]
    assert (
        reduce.main(
            [path, str(tmp_path / "out.sid"), "--test", "true", "--passes", "trim"], "reduce"
        )
        == 0
    )


def test_port_selected_play(tmp_path, write):
    body = bytes.fromhex("60 a935 8501 ad00a0 aa bd0020 a937 8501 ad00a0 aa bd0021 60")
    raw = sid(image=body, play=0x1001, songs=2)
    path = write("port.sid", raw)
    img = sid_image(raw)
    states, play = proof.starts(img, ())
    assert all(s.memory[1] == img.ports[play] for s in states)
    dest = str(tmp_path / "saved")
    status, _, err = run_cli("dis", path, "--run", "--save", dest, "--frames", "2")
    assert status == 0, err
    _, data = snapshot.restore(dest)
    got = data.got
    assert got.banks[0x1005] == {5} and got.banks[0x1010] == {7}
    assert got.accesses[0x1009, False] == {0x2000 + states[0].memory[0xA000]}
    assert got.accesses[0x1014, False] == {0x2194}
    status, out, err = run_cli("why", dest, "pc:1014")
    assert status == 0 and "song state 1 (banked exact)" in out, err
    assert run_cli("why", dest, "cell:FB")[0] == 2
    status, out, err = run_cli("why", dest, "cell:A000")
    assert status == 0 and "bank 7 basic" in out and "bank 5 ram" in out, err
    assert "148" in out
    status, out, err = run_cli("why", dest, "cell:A000@1010")
    assert status == 0 and "before $1010, song 2: 148" in out, err
    assert run_cli("why", dest, "cell:D400@1010")[0] == 2
    assert run_cli("why", dest, "sides")[0] == 0
    assert run_cli("dis", path, "--run", "--synth", "--frames", "1")[0] == 0
    assert ask.main([path, "fact:load:1014:2194", "--calls", "1,2"], "ask") == 0
    assert ask.main([path, "fact:load:1014@synthetic", "--frames", "2"], "ask") == 1
    assert not run.extents(img)
    assert proof.repeat(states, play, 1) == {1: None, 2: None}


def test_under_kernal(write):
    raw = sid(load=0xE000, init=0xE000, play=0xE001, image=bytes.fromhex("60 ad05e0 60 5a"))
    img = sid_image(raw)
    states, play = proof.starts(img, ())
    assert states[0].memory[1] & 7 == 5
    got = proof.analyze(img, run.observe(img, 1))
    assert got.got.banks[play] == {5}
    assert play in got.joined.starts and not got.notes
    assert got.lay.kind(0xE005) == "data"
    path = write("kernal.sid", raw)
    assert "banked exact" in run_cli("why", path, "pc:E001", "--frames", "1")[1]
    assert proof.repeat(states, play, 8) == {1: 1}


def test_mapped_witness(tmp_path, write):
    body = bytes.fromhex("60 ad1210 f004 a935 8501 ad00a0 aa bd0020 60 00")
    raw = sid(image=body, play=0x1001)
    img = sid_image(raw)
    path = write("switch.sid", raw)
    dest = str(tmp_path / "stored")
    status, _, err = run_cli("dis", path, "--run", "--synth", "--save", dest, "--frames", "1")
    assert status == 0, err
    _, data = snapshot.restore(dest)
    assert data.got.bank_accesses[0x100E, False, 7] == {0x2094}
    (witness,) = data.synthetic.runs
    assert witness.facts.bank_accesses[0x100E, False, 5] == {0x2000 + witness.state[0xA000]}
    status, out, err = run_cli("why", dest, "pc:100E")
    assert status == 0 and "bank 5" in out and "bank 7" in out, err
    status, out, err = run_cli("why", dest, "side:1004-1006", "--expect", "synthetic")
    assert status == 0 and "closed" in out, err
    assert ask.main([path, "fact:load:100E@synthetic", "--frames", "1"], "ask") == 0
    status, out, err = run_cli("why", dest, "cell:A000")
    assert status == 0 and "synthetic run" in out and "bank 7 basic" in out, err
    with pytest.raises(facts.Unproven, match="operand values"):
        mapped.verify(img, 0x1001, witness._replace(facts=replace(witness.facts, bank_values={})))
    bad = replace(witness.facts, bank_accesses={})
    with pytest.raises(facts.Unproven, match="data by bank"):
        mapped.verify(img, 0x1001, witness._replace(facts=bad))


def test_mapped_pointer_prefix():
    body = bytes.fromhex("60 a935 8501 a900 85fb a920 85fc b1fb 8d00d4 60")
    img = sid_image(sid(image=body, play=0x1001))
    data = proof.analyze(img, run.observe(img, 1), calls={1: 4})
    mapped.replay(img, data.states[0].memory, 0x1001, data.got)
    assert data.got.outputs == {(5, 0xD400)}
    assert data.got.bank_accesses[0x100D, False, 5] == {0xFB, 0xFC, 0x2000}


def test_banking_first_reached_in_witness():
    body = bytes.fromhex("60 ad0f10 f007 a935 8501 ad00a0 60 00")
    img = sid_image(sid(image=body, play=0x1001))
    data = proof.analyze(img, run.observe(img, 1))
    assert data.got.banks[0x100D] == {7}
    assert data.synthetic.facts.bank_accesses[0x100A, False, 5] == {0xA000}
    assert data.joined.banks[0x100D] == [5, 7]


def test_return_sentinel_collision():
    img = sid_image(sid(image=bytes.fromhex("4c0200 60"), play=0x1003))
    with pytest.raises(RuntimeError, match="did not return"):
        proof.starts(img, ())
    body = bytes.fromhex("a960 8502 60 200200 60")
    img = sid_image(sid(image=body, play=0x1005))
    states, pc = proof.starts(img, ())
    image = states[0].memory
    got = workers.banked([image], pc, 1)
    assert 2 in got.executed
    with pytest.raises(facts.Unproven, match="return sentinel"):
        mapped.replay(img, image, pc, got)
    with pytest.raises(facts.Unproven, match="failed to return"):
        mapped.replay(img, image, pc, replace(got, executed={pc}))


def test_mapped_extent(write):
    body = bytes.fromhex("60 a935 8501 a202 bd00a0 ca 10fa a937 8501 a202 bd00a0 ca 10fa 60")
    raw = sid(image=body, play=0x1001, songs=1)
    path = write("extent.sid", raw)
    img = sid_image(raw)
    (extent,) = run.extents(img)
    assert (extent.start, extent.end) == (0xA000, 0xA003)
    status, out, err = run_cli("why", path, "end:A001", "--frames", "1")
    assert status == 0, err
    assert "bank 5 ram" in out and "bank 7 rom" in out
    assert "observed end $A003" in out


def test_joint_inputs_and_mapped_operand_slots(write):
    body = bytes.fromhex("60 a935 8501 ad0011 2d0111 d001 ea 60")
    raw = sid(image=body.ljust(258, b"\0"), play=0x1001)
    path = write("joint.sid", raw)
    img = sid_image(raw)
    data = proof.analyze(img, run.observe(img, 1))
    (witness,) = data.synthetic.runs
    assert [a for a, _, _ in witness.changed] == [0x1100, 0x1101]
    assert (0x100B, 0x100E) in witness.facts.edges
    for a in ("1100", "1101"):
        status, out, err = run_cli("why", path, "cell:" + a, "--frames", "1")
        assert status == 0, err
        assert "bank 5 ram" in out and "synthetic run" in out


def test_mapped_joint_input_held_by_init(write):
    body = bytes.fromhex("a900 8d0011 60 a935 8501 ad0011 2d0111 d001 ea 60")
    path = write("held.sid", sid(image=body.ljust(258, b"\0"), play=0x1006))
    status, out, err = run_cli("why", path, "side:1010-1013", "--frames", "1")
    assert status == 0, err
    assert "open" in out and "incompatible joint input domains" in out


def test_indirect_dispatch_keeps_mapping_and_pointer(write):
    body, s = acme.assemble("""
*=$1000
init lda #<first
     sta $f9
     lda #>first
     sta $fa
     lda #<second
     sta $fb
     lda #>second
     sta $fc
     rts
play lda $01
     eor #2
     sta $01
     and #2
     ora #$f9
     sta jump+1
jump jmp ($00f9)
first rts
second rts
""")
    raw = sid(image=body, play=s["play"])
    path = write("indirect.sid", raw)
    img = sid_image(raw)
    data = proof.analyze(img, run.observe(img, 1), calls={1: 4})
    q = s["jump"]
    assert data.got.bank_jumps == {(q, 5, 0xF9): {s["first"]}, (q, 7, 0xFB): {s["second"]}}
    image = data.states[0].memory
    mapped.replay(img, image, data.play, data.got)
    with pytest.raises(facts.Unproven, match="indirect jumps"):
        mapped.replay(img, image, data.play, replace(data.got, bank_jumps={}))
    status, out, err = run_cli("why", path, f"pc:{q:04X}", "--frames", "1")
    assert status == 0, err
    assert f'bank 5 dispatch ${q:04X} via ram ($00F9) to ${s["first"]:04X}' in out
    assert f'bank 7 dispatch ${q:04X} via ram ($00FB) to ${s["second"]:04X}' in out
    status, _, err = run_cli("dis", path, "--run", "--frames", "2", "--source", "--check")
    assert status == 0, err


@pytest.mark.parametrize(
    "code", ["a200 ad0011 3d0011 2d0111 d001 ea 60", "ad0011 cd0111 d006 ad0011 d001 ea 60"]
)
def test_aliased_and_dependent_sites(code):
    branch = 0x1010
    raw = sid(image=bytes.fromhex("60 a935 8501 " + code).ljust(258, b"\0"), play=0x1001)
    img = sid_image(raw)
    data = proof.analyze(img, run.observe(img, 1))
    by = {r.side: r for r in data.synthetic.runs}
    witness = by[branch, branch + 3]
    assert [a for a, _, _ in witness.changed] == [0x1100, 0x1101]
    assert witness.state[0x1100] == witness.state[0x1101] != 0


@pytest.mark.parametrize(
    "condition,target,expected",
    [("8501 18 b001", "1007", "unreachable"), ("a501 ea d001", "1006", "open")],
)
def test_mapped_branch_evidence(write, condition, target, expected):
    path = write("carry.sid", sid(image=bytes.fromhex("60 " + condition + " ea 60"), play=0x1001))
    status, out, err = run_cli("why", path, f"side:1004-{target}", "--frames", "1")
    assert status == 0, err
    assert expected in out
    assert ("flag ranges" in out) == (expected == "unreachable")
    assert "condition $1004" in out


def test_saved_verified_witnesses(write, tmp_path):
    raw = sid(image=bytes.fromhex("60 a935 8501 ad0011 d001 ea 60").ljust(257, b"\0"), play=0x1001)
    path = write("branch.sid", raw)
    manifest = tmp_path / "witnesses.json"
    args = ["--calls", "1", path]
    assert check_banked.main([*args, "--save-witnesses", str(manifest)]) == 0
    record = json.loads(manifest.read_text(encoding="utf8"))
    (key,) = record
    assert record[key][0].startswith("1008-100B ")
    require = [*args, "--require-witnesses", str(manifest)]
    assert check_banked.main(require) == 0
    record[key].append("missing")
    manifest.write_text(json.dumps(record), encoding="utf8")
    assert check_banked.main(require) == 1
