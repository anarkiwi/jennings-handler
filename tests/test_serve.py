"""``serve`` and the ``debug`` command ``serve``: a session's machine served by vagrant-moses'
VICE binary monitor in a thread, driven by vice-driver's ``BinMon`` client; no VICE runs."""

import socket
import threading
from concurrent.futures import Future

import c64prot
import pytest
from conftest import d64, run_cli
from test_drive_debug import CODE, MARK, RTS, STORE, VALUE, needs_roms, session
from test_session import LOOP, MAIN, SUB as LOOP_SUB, stub
from vagrant_moses import binmon
from vice_driver.binmon import CHECK_EXEC, CHECK_STORE, MEMSPACE_DRIVE8, BinMon

from jennings_handler import debug, serve
from jennings_handler.session import SessionError

#: The store of X to $0400 in :data:`test_session.LOOP`.
COUNT, STX = 0x0400, MAIN + 3


@pytest.fixture(name="bound")
def bound_address(monkeypatch):
    address = Future()
    serve_machine = binmon.serve

    def listen(*args, ready, **kw):
        def on_listen(at):
            ready(at)
            address.set_result(at)

        return serve_machine(*args, ready=on_listen, **kw)

    monkeypatch.setattr(binmon, "serve", listen)
    return address


class Served:
    """``target(ready)`` run in a thread until a client's QUIT: its result or exception."""

    def __init__(self, target, address=None):
        self.address, self.result, self.error = address or Future(), None, None
        self.thread = threading.Thread(target=self._run, args=(target,), daemon=True)
        self.thread.start()

    def _run(self, target):
        try:
            self.result = target(self.address.set_result)
        except Exception as e:  # pylint: disable=broad-exception-caught
            self.error = e

    def client(self):
        return BinMon(*self.address.result(timeout=30), auto_resume=False)

    def join(self):
        self.thread.join(30)
        assert not self.thread.is_alive()
        if self.error is not None:
            raise self.error
        return self.result


def test_a_c64_store_checkpoint_and_its_cpu_history():
    s = stub(LOOP)
    served = Served(lambda ready: s.serve(port=0, history=64, ready=ready))
    with served.client() as client:
        point = client.checkpoint_set(COUNT, op=CHECK_STORE, stop_when_hit=True)
        client.wait_for_checkpoint(point.checknum)
        count = client.mem_get(COUNT, COUNT)[0]
        history = client.cpuhistory_get(3)
        client.quit()
    served.join()
    assert count == 1 and [(h.pc, h.x) for h in history] == [(MAIN, 0), (MAIN + 2, 0), (STX, 1)]
    assert s.peek(COUNT) == count and s.back().reason == "start"
    assert s.pc == STX + 3 and s.step().pc == LOOP_SUB and s.back().reason == "back"
    assert s.pc == STX + 3 and s.back().reason == "start"


@needs_roms
def test_a_drive_store_checkpoint_on_uploaded_code(tmp_path):
    path = tmp_path / "mw.d64"
    path.write_bytes(d64([("MW", c64prot.drive_mw()[0])]))
    s = session(str(path))
    served = Served(lambda ready: s.serve(port=0, ready=ready))
    with served.client() as client:
        at = client.checkpoint_set(STORE, op=CHECK_EXEC, stop_when_hit=True, memspace=1)
        client.wait_for_checkpoint(at.checknum, timeout=60)
        before = client.mem_get(MARK, MARK, memspace=MEMSPACE_DRIVE8)[0]
        regs = client.registers_get(MEMSPACE_DRIVE8)
        client.checkpoint_delete(at.checknum)
        point = client.checkpoint_set(MARK, op=CHECK_STORE, stop_when_hit=True, memspace=1)
        client.wait_for_checkpoint(point.checknum, timeout=60)
        after = client.mem_get(MARK, MARK, memspace=MEMSPACE_DRIVE8)[0]
        history = client.cpuhistory_get(2, memspace=MEMSPACE_DRIVE8)
        client.quit()
    served.join()
    assert (before, regs[3], regs[0], after) == (0, STORE, VALUE, VALUE)
    assert [h.pc for h in history] == [CODE, STORE]
    assert s.m.history_armed and s.m.drive_history_armed(8)
    assert s.peek(MARK) == VALUE and s.pc == RTS
    assert s.step().unit == 8 and s.back().reason == "start" and s.pc == RTS


def test_quit_returns_control_to_the_debugger(capsys, bound):
    s = stub(LOOP)
    d = debug.Debugger(s)

    def client():
        with BinMon(*bound.result(timeout=30), auto_resume=False) as c:
            c.advance_instructions(2)
            c.quit()

    t = threading.Thread(target=client, daemon=True)
    t.start()
    d.run("serve 0")
    port = bound.result()[1]
    t.join(30)
    out = capsys.readouterr().out
    assert out.startswith("serving on 127.0.0.1:%d until QUIT" % port)
    assert "served: the reverse history starts here\n  1003 " in out
    assert s.pc == MAIN + 3 and s.back().reason == "start"
    for bad, why in (
        ("serve 1 2", r"serve \[PORT\]"),
        ("serve x", "bad port"),
        ("serve -1", "range"),
    ):
        with pytest.raises(debug.CommandError, match=why):
            d.run(bad)


def test_a_port_in_use_is_a_session_error():
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        with pytest.raises(SessionError, match="serve 127.0.0.1:%d" % taken.getsockname()[1]):
            stub(LOOP).serve(port=taken.getsockname()[1])


def test_serve_an_image_until_quit(write, bound):
    path = write("t.prg", bytes([0x00, 0x10]) + bytes([0xEA, 0x4C, 0x00, 0x10]))
    argv = ["serve", path, "--stub", "--entry", "1000"]
    served = Served(lambda _: run_cli(*argv, "--port", "0"), bound)
    with served.client() as client:
        client.advance_instructions(1)
        pc = client.registers_get()[3]
        client.quit()
    code, out, err = served.join()
    assert (code, out, pc) == (0, "", 0x1001)
    assert "serving %s on 127.0.0.1:%d until QUIT" % (path, bound.result()[1]) in err
    assert "warning" not in err


def test_serve_refusals(write):
    code, _, err = run_cli("serve", write("x.prg", b"\x00\x10\x60"), "--stub")
    assert code == 1 and "debug needs" in err
    for port in ("-1", "65536", "x"):
        with pytest.raises(SystemExit):
            serve.main(["x.prg", "--port", port])


def test_only_loopback_hosts_go_unwarned():
    assert serve.warning("127.0.0.1") is None and serve.warning("::1") is None
    assert serve.warning("localhost") is None
    assert "no authentication" in serve.warning("0.0.0.0")
    assert serve.warning("no-such-host.invalid") is not None
