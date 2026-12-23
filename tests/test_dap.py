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

    def step(self, command, reason="step"):
        self.request(command, threadId=1)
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
