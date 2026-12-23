"""DAP transcripts over a bidirectional byte stream."""

import base64
import io
import json
import socket
import subprocess
from pathlib import Path
import sys
from concurrent.futures import ThreadPoolExecutor
from itertools import count

import pytest
from asm import assemble
from jennings import acme
from test_session import LOOP, needs_roms

from jennings_handler import dap


class Client:
    def __init__(self, stream):
        self.stream = stream
        self.sequence = count(1)

    def receive(self):
        size = int(self.stream.readline().split(b":")[1])
        assert self.stream.readline() == b"\r\n"
        return json.loads(self.stream.read(size))

    def event(self, name):
        item = self.receive()
        assert item["event"] == name
        return item["body"]

    def request(self, command, success=True, **args):
        seq = next(self.sequence)
        payload = json.dumps(
            {"type": "request", "command": command, "seq": seq, "arguments": args}
        ).encode()
        self.stream.write(f"Content-Length: {len(payload)}\r\n\r\n".encode() + payload)
        self.stream.flush()
        item = self.receive()
        assert item["request_seq"] == seq and item["success"] is success, item
        return item["body"] if success else item["message"]

    def step(self, command, reason="step", **args):
        self.request(command, threadId=1, **args)
        event = self.event("stopped")
        assert event["reason"] == reason, event
        return self.request("stackTrace", threadId=1)["stackFrames"][0][
            "instructionPointerReference"
        ]


@pytest.fixture(name="client")
def fixture_client():
    local, remote = socket.socketpair()
    local.settimeout(10)
    with ThreadPoolExecutor(max_workers=1) as executor:
        with local, remote, remote.makefile("rwb") as server:
            job = executor.submit(dap.serve, server, server)
            with local.makefile("rwb") as stream:
                yield Client(stream)
            local.close()
            job.result(timeout=10)


@pytest.fixture(name="program")
def fixture_program(write):
    return {
        "program": write("loop.bin", assemble(LOOP)),
        "base": "1000",
        "entry": "1000",
        "stub": True,
        "symbols": [write("loop.sym", b"counter = $0400\nsub = $1100\n")],
    }


def test_inspection(client, program):
    request = client.request
    assert request("initialize")["supportsStepBack"]
    assert "launch" in request("threads", False)
    request("launch", **program)
    client.event("initialized")
    request("configurationDone")
    assert client.event("stopped")["reason"] == "entry"
    assert request("threads")["threads"][0]["id"] == 1
    (frame,) = request("stackTrace", threadId=1)["stackFrames"]
    (scope,) = request("scopes", frameId=frame["id"])["scopes"]
    regs = request("variables", variablesReference=scope["variablesReference"])["variables"]
    assert ("pc", "0x1000") in {(v["name"], v["value"]) for v in regs}
    assert request("evaluate", expression="@counter + x")["result"] == "0x400"
    assert "unknown" in request("evaluate", False, expression="xyz")
    assert "offset" in request("readMemory", False, memoryReference="0", offset=-1, count=3)
    data = request("readMemory", memoryReference="0x1000", count=2)
    assert base64.b64decode(data["data"]) == b"\xa2\x00"
    assert request("readMemory", memoryReference="0xd400", count=2)["unreadableBytes"] == 2
    assert client.step("stepIn") == "0x1002"
    insns = request(
        "disassemble", memoryReference="0x1002", instructionOffset=-1, instructionCount=4
    )["instructions"]
    assert insns[0]["address"] == "0x1000" and "sub" in insns[-1]["instruction"]
    assert (
        request("disassemble", memoryReference="0x1100", instructionOffset=1, instructionCount=1)[
            "instructions"
        ][0]["address"]
        == "0x1103"
    )
    assert client.step("stepBack") == "0x1000"
    assert "unsupported" in request("blah", False)
    request("disconnect")
    client.event("terminated")


def test_breaks(client, program):
    request = client.request
    request("launch", **program)
    client.event("initialized")
    request("configurationDone")
    client.event("stopped")
    result = request(
        "setInstructionBreakpoints",
        breakpoints=[
            {"instructionReference": "0x1100", "condition": "x==2"},
            {"instructionReference": "oops"},
        ],
    )
    assert [b["verified"] for b in result["breakpoints"]] == [True, False]
    assert client.step("continue", "breakpoint") == "0x1100"
    assert client.step("next") == "0x1103"
    assert client.step("next") == "0x1106"
    assert client.step("stepOut") == "0x1009"
    assert client.step("reverseContinue", "breakpoint") == "0x1100"
    request("setInstructionBreakpoints", breakpoints=[])
    info = request("dataBreakpointInfo", name="counter")
    request(
        "setDataBreakpoints",
        breakpoints=[{"dataId": info["dataId"], "accessType": "write", "condition": "value==3"}],
    )
    assert client.step("continue", "data breakpoint") == "0x1006"
    assert client.step("reverseContinue", "entry") == "0x1000"
    request("terminate")
    client.event("terminated")


def test_pause(client, program):
    request = client.request
    request("launch", stopOnEntry=False, **program)
    client.event("initialized")
    request("configurationDone")
    assert "pause" in request("stepIn", False, threadId=1)
    request("pause", threadId=1)
    assert client.event("stopped")["reason"] == "pause"


@needs_roms
def test_drive(client, program):
    client.request("launch", drives=["8:1541"], **program)
    client.event("initialized")
    assert client.request("threads")["threads"][1]["id"] == 8
    stack = client.request("stackTrace", threadId=8)
    assert stack["stackFrames"][0]["instructionPointerReference"].startswith("0x8")


def test_bad_message(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"oops: test\r\n\r\n")))
    assert dap.main([], "dap") == 2


def test_vscode_launcher():
    folder = Path(__file__).resolve().parents[1] / "vscode"
    package = json.loads((folder / "package.json").read_text(encoding="utf8"))
    debugger = package["contributes"]["debuggers"][0]
    config = debugger["initialConfigurations"][0]
    assert config["type"] == debugger["type"] and config["request"] == "launch"
    request = b'{"type":"request","seq":1,"command":"initialize"}'
    reply = subprocess.run(
        [folder / debugger["program"]],
        input=f"Content-Length: {len(request)}\r\n\r\n".encode() + request,
        check=True,
        capture_output=True,
        timeout=30,
    )
    body = Client(io.BytesIO(reply.stdout)).receive()
    assert body["success"] and body["body"]["supportsDisassembleRequest"]


def test_source_breakpoints_and_frames(client, program, write, tmp_path):
    request = client.request
    path = write(
        "loop.asm",
        b"""*=$1000
ldx #0
loop inx
stx $400
jsr sub
jmp loop
*=$1100
sub inc $d020
jsr leaf
rts
*=$1200
leaf lda $400
sta $401
rts
""",
    )
    request("launch", source=path, **program)
    client.event("initialized")
    (source,) = request("loadedSources")["sources"]
    assert source["path"] == path
    assert request("breakpointLocations", source=source, line=6, endLine=8)["breakpoints"] == [
        {"line": 6},
        {"line": 8},
    ]
    result = request(
        "setBreakpoints",
        source=source,
        breakpoints=[{"line": 7}, {"line": 12, "condition": "x==2"}],
    )
    assert [bp["verified"] for bp in result["breakpoints"]] == [False, True]
    request(
        "setInstructionBreakpoints",
        breakpoints=[{"instructionReference": "0x1200", "condition": "x==3"}],
    )
    request("configurationDone")
    client.event("stopped")
    assert client.step("continue", "breakpoint") == "0x1200"
    assert request("evaluate", expression="x")["result"] == "0x2"
    frames = request("stackTrace", threadId=1)["stackFrames"]
    assert [frame["line"] for frame in frames] == [12, 9, 5]
    assert request("stackTrace", threadId=1, startFrame=1, levels=1)["stackFrames"] == frames[1:2]
    caller = frames[1]["id"]
    assert request("evaluate", expression="pc", frameId=caller)["result"] == "0x1103"
    assert "read-only" in request(
        "setVariable", False, variablesReference=caller, name="x", value="0"
    )
    assert "unknown frame" in request("variables", False, variablesReference=0x81)
    assert client.step("stepBack") == "0x1103"
    assert request("stackTrace", threadId=1)["totalFrames"] == 2
    saved = str(tmp_path / "groups.jhs")
    request("jennings/checkpoint", path=saved)
    request("launch", source=path, resume=saved, **program)
    client.event("initialized")
    request("setBreakpoints", source=source, breakpoints=[])
    assert client.step("continue", "breakpoint") == "0x1200"
    assert request("evaluate", expression="x")["result"] == "0x3"


def test_source_errors_and_ld65(client, program, write):
    assert "disagrees" in client.request(
        "launch", False, source=write("bad.asm", b"*=$1000\nnop"), **program
    )
    assert client.request(
        "launch", False, source=write("broken.asm", b"*=$1000\nlda undef"), **program
    )
    debug_file = write(
        "demo.dbg",
        b"""version\tmajor=2,minor=0
line\tid=0,file=0,line=22,span=0+1
line\tid=1,file=0,line=23
span\tid=0,seg=2,start=0,size=2
span\tid=1,seg=2,start=2,size=1
seg\tid=2,name="CODE",start=0x001000
file\tid=0,name="project.s"
""",
    )
    client.request("launch", sourceMap=debug_file, **program)
    client.event("initialized")
    instructions = client.request("disassemble", memoryReference="0x1000", instructionCount=2)[
        "instructions"
    ]
    assert all(
        item["line"] == 22 and item["location"]["name"] == "project.s" for item in instructions
    )
    client.request("configurationDone")
    client.event("stopped")
    assert client.step("next", granularity="instruction") == "0x1002"
    assert client.step("stepBack") == "0x1000"
    assert client.step("stepIn", granularity="line") == "0x1003"


@pytest.mark.parametrize("suffix", ["json", "jhs"])
def test_live_edits(client, program, tmp_path, write, suffix):
    request = client.request
    source = write("relocated.acme", b"*=$0800\nldx #0\ninx\n")
    request("launch", source=source, sourceOffset=0x800, **program)
    client.event("initialized")
    request("configurationDone")
    client.event("stopped")
    assert client.step("stepIn") == "0x1002"
    assert "invalid register" in request(
        "setVariable", False, variablesReference=1, name="x", value="$100"
    )
    assert request("setVariable", variablesReference=1, name="x", value="4+2")["value"] == "0x6"
    data = base64.b64encode(b"\xca\x8e").decode()
    assert "outside" in request("writeMemory", False, memoryReference="0xffff", data=data)
    assert request("writeMemory", memoryReference="0x1002", data=data)["bytesWritten"] == 2
    top = request("stackTrace", threadId=1)["stackFrames"][0]
    assert top["line"] == 3 and top["name"].endswith("[modified]")
    assert client.step("stepIn") == "0x1003"
    assert request("evaluate", expression="x")["result"] == "0x5"
    assert client.step("stepBack") == "0x1002"
    assert request("evaluate", expression="x")["result"] == "0x6"
    assert client.step("stepBack", "entry") == "0x1002"
    assert client.step("stepIn") == "0x1003"
    path = str(tmp_path / f"point.{suffix}")
    request("jennings/checkpoint", path=path)
    request("launch", resume=path, **program)
    client.event("initialized")
    assert request("evaluate", expression="x")["result"] == "0x5"
    assert request("evaluate", expression="pc")["result"] == "0x1003"
    assert client.step("stepBack") == "0x1002"
    assert client.step("stepIn") == "0x1003"


def test_brk_frame(client, write):
    code, _ = acme.assemble("""*=$1000
 sei
 lda #$35
 sta $01
 lda #0
 sta $fffe
 lda #$11
 sta $ffff
 brk
 nop
 nop
*=$1100
 inx
 rti
""")
    request = client.request
    request("launch", program=write("handler.prg", b"\0\x10" + code), entry="1000", stub=True)
    client.event("initialized")
    request("configurationDone")
    client.event("stopped")
    for _ in range(9):
        client.step("stepIn")
    active, interrupted = request("stackTrace", threadId=1)["stackFrames"]
    assert active["instructionPointerReference"] == "0x1101"
    assert (
        interrupted["name"].startswith("BRK")
        and interrupted["instructionPointerReference"] == "0x100f"
    )
    assert request("evaluate", expression="x", frameId=interrupted["id"])["result"] == "0x0"
    assert client.step("stepIn") == "0x1011"
    assert request("stackTrace", threadId=1)["totalFrames"] == 1


def test_hardware_irq_stack(client, write):
    code, _ = acme.assemble("""*=$1000
 sei
 lda #$35
 sta $01
 lda #0
 sta $fffe
 lda #$11
 sta $ffff
 lda #$7f
 sta $dc0d
 lda $dc0d
 lda #10
 sta $dc04
 lda #0
 sta $dc05
 lda #$81
 sta $dc0d
 lda #$19
 sta $dc0e
 cli
wait jmp wait
*=$1100
 inx
 lda $dc0d
 rti
""")
    request = client.request
    request("launch", program=write("irq.prg", b"\0\x10" + code), entry="1000", stub=True)
    client.event("initialized")
    request("configurationDone")
    client.event("stopped")
    request("setInstructionBreakpoints", breakpoints=[{"instructionReference": "0x1101"}])
    assert client.step("continue", "breakpoint") == "0x1101"
    _, parent = request("stackTrace", threadId=1)["stackFrames"]
    assert parent["name"].startswith("IRQ")
    assert parent["instructionPointerReference"] == client.step("stepOut")
