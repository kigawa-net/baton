import importlib.machinery
import importlib.util
import os
import struct
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False  # テストは実ファイルに書かない
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


def masked_frame(opcode, payload):
    mask = b"\x01\x02\x03\x04"
    enc = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return bytes([0x80 | opcode, 0x80 | len(payload)]) + mask + enc


class HandshakeTest(unittest.TestCase):
    def test_accept_vector(self):
        # RFC 6455 の例。
        self.assertEqual(
            baton.ws_accept_key("dGhlIHNhbXBsZSBub25jZQ=="),
            "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=",
        )

    def test_ok(self):
        raw = baton.ws_handshake_response({
            "Upgrade": "websocket",
            "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==",
            "Sec-WebSocket-Version": "13",
        })
        text = raw.decode("latin-1")
        self.assertIn("101 Switching Protocols", text)
        self.assertIn("s3pPLMBiTxaQ9kYGzzhZRbK+xOo=", text)

    def test_no_upgrade(self):
        with self.assertRaises(baton.RelayError):
            baton.ws_handshake_response({"Sec-WebSocket-Key": "x", "Sec-WebSocket-Version": "13"})

    def test_bad_version(self):
        with self.assertRaises(baton.RelayError):
            baton.ws_handshake_response({
                "Upgrade": "websocket",
                "Sec-WebSocket-Key": "x",
                "Sec-WebSocket-Version": "12",
            })


class FrameTest(unittest.TestCase):
    def test_encode_small(self):
        raw = baton.ws_encode(0x2, b"hi")
        self.assertEqual(raw, b"\x82\x02hi")

    def test_encode_16bit(self):
        payload = b"a" * 200
        raw = baton.ws_encode(0x2, payload)
        self.assertEqual(raw[:4], b"\x82\x7e" + struct.pack(">H", 200))
        self.assertEqual(raw[4:], payload)

    def test_encode_64bit(self):
        payload = b"b" * 70000
        raw = baton.ws_encode(0x2, payload)
        self.assertEqual(raw[:2], b"\x82\x7f")
        self.assertEqual(struct.unpack(">Q", raw[2:10])[0], 70000)

    def test_roundtrip_masked(self):
        payload = "こんにちは".encode("utf-8")
        parsed = baton.ws_parse_one(masked_frame(0x2, payload))
        self.assertIsNotNone(parsed)
        opcode, out, consumed = parsed
        self.assertEqual(opcode, 0x2)
        self.assertEqual(out, payload)

    def test_incomplete(self):
        self.assertIsNone(baton.ws_parse_one(b"\x82"))
        full = masked_frame(0x2, b"abc")
        self.assertIsNone(baton.ws_parse_one(full[:-1]))

    def test_unmasked_rejected(self):
        with self.assertRaises(baton.WSProtoError) as ctx:
            baton.ws_parse_one(b"\x82\x02hi")
        self.assertEqual(ctx.exception.code, 1002)

    def test_big_control_rejected(self):
        payload = b"x" * 126
        mask = b"\x01\x02\x03\x04"
        enc = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        raw = b"\x88\xfe" + struct.pack(">H", 126) + mask + enc
        with self.assertRaises(baton.WSProtoError):
            baton.ws_parse_one(raw)

    def test_clamp(self):
        self.assertEqual(baton.clamp_int("200", 80, 10, 300), 200)
        self.assertEqual(baton.clamp_int("9999", 80, 10, 300), 300)
        self.assertEqual(baton.clamp_int("abc", 80, 10, 300), 80)


class TerminalBackendTest(unittest.TestCase):
    """セッションの backend と同じ pod でシェルを開く。"""

    def test_backend_name_from_query(self):
        baton.SESSION_BACKEND.clear()
        self.addCleanup(baton.SESSION_BACKEND.clear)
        self.assertEqual(baton.terminal_backend_name(""), "main")
        self.assertEqual(baton.terminal_backend_name("cols=80"), "main")
        self.assertEqual(baton.terminal_backend_name("backend=docs"), "docs")
        baton.SESSION_BACKEND["ses_x"] = "docs"
        self.assertEqual(baton.terminal_backend_name("session=ses_x"), "docs")
        # 明示指定が優先（SESSION_BACKEND が未学習でも動く）。
        self.assertEqual(baton.terminal_backend_name("session=ses_x&backend=other"), "other")
        # セッションIDの形式でないものは無視する。
        self.assertEqual(baton.terminal_backend_name("session=../../etc"), "main")

    def test_pod_exec_argv(self):
        argv = baton.pod_exec_argv("docs", "/home/kigawa/dev/x y")
        self.assertEqual(argv[:5], [baton.KUBECTL_BIN, "--context",
                                    baton.KUBECTL_CONTEXT, "-n", baton.PODS_NAMESPACE])
        self.assertIn("-it", argv)
        self.assertIn("deploy/opencode-backend-docs", argv)
        script = argv[-1]
        self.assertIn("cd '/home/kigawa/dev/x y'", script)
        self.assertIn("/bin/bash -i", script)
        self.assertIn("/bin/sh -i", script)

    def test_pod_exec_argv_without_directory(self):
        argv = baton.pod_exec_argv("docs", "")
        self.assertNotIn("cd ", argv[-1])

    def test_pty_argv_local_and_unknown(self):
        self.assertIsNone(baton.terminal_pty_argv("main", "/tmp"))
        self.assertIsNone(baton.terminal_pty_argv("", "/tmp"))
        cfg = {"default": "main", "order": ["main", "docs"],
               "backends": {"main": {"name": "main"},
                            "docs": {"name": "docs", "url": "http://h:1"}}}
        with mock.patch.object(baton, "load_backends", return_value=cfg):
            argv = baton.terminal_pty_argv("docs", "/tmp")
            self.assertIn("deploy/opencode-backend-docs", argv)
            with self.assertRaises(baton.RelayError):
                baton.terminal_pty_argv("nope", "/tmp")

    def test_session_argv_reaches_spawn(self):
        # 中継が argv（pod 内シェル）をそのまま spawn_pty に渡すこと。
        import socket
        import tempfile
        import threading

        captured = {}
        real_spawn = baton.spawn_pty

        def fake_spawn(directory, argv=None, cols=80, rows=24):
            captured["argv"] = argv
            captured["dir"] = directory
            return real_spawn(tempfile.gettempdir(), ["/bin/sh", "-c", "printf hi"])

        srv, cli = socket.socketpair()
        baton.spawn_pty = fake_spawn
        thread = threading.Thread(
            target=baton.run_terminal_session,
            args=(srv, tempfile.gettempdir(), 80, 24, ["kubectl", "exec"]),
            daemon=True,
        )
        try:
            thread.start()
            thread.join(timeout=5)
            self.assertEqual(captured.get("argv"), ["kubectl", "exec"])
        finally:
            baton.spawn_pty = real_spawn
            try:
                cli.close()
            except OSError:
                pass
            try:
                srv.close()
            except OSError:
                pass
            thread.join(timeout=3)


class VendorTest(unittest.TestCase):
    def test_embedded(self):
        self.assertGreater(len(baton.XTERM_JS), 100000)
        self.assertIn("Terminal", baton.XTERM_JS)
        self.assertIn(".xterm", baton.XTERM_CSS)
        self.assertIn("FitAddon", baton.FIT_JS)

    def test_html_wiring(self):
        html = baton.index_html()
        for needle in ("/vendor/xterm.js", "/vendor/xterm.css", "/vendor/fit.js",
                       'id="termbox"', 'id="terminal"', "/terminal/ws", "composerbox",
                       "&session=", "&backend="):
            self.assertIn(needle, html)


class PtyTest(unittest.TestCase):
    def test_spawn_echo(self):
        import select as select_mod
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            master, pid = baton.spawn_pty(tmp, ["/bin/sh", "-c", "printf hello"])
            out = b""
            for _ in range(100):
                done, _ = os.waitpid(pid, os.WNOHANG)
                r, _, _ = select_mod.select([master], [], [], 0.1)
                if master in r:
                    try:
                        chunk = os.read(master, 65536)
                    except OSError:
                        break
                    if chunk:
                        out += chunk
                if done and not r:
                    break
            try:
                os.close(master)
            except OSError:
                pass
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass
            self.assertIn(b"hello", out)


@unittest.skipUnless(__import__("shutil").which("node"), "node is required")
class TermSessionTest(unittest.TestCase):
    def test_per_session_keys_and_lru(self):
        # セッションごとに別 PTY を持ち、上限を超えたら使っていないものから捨てる。
        import subprocess
        source = (ROOT / "baton").read_text(encoding="utf-8")
        start = "// --- terminal sessions (shared, testable) ---"
        end = "// --- /terminal sessions ---"
        block = source[source.index(start) + len(start):source.index(end)]
        script = block + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
check("key-session", termEntryKey("ses_abc"), "ses_abc");
check("key-none", termEntryKey(null), "");
check("key-empty", termEntryKey(""), "");
check("keep-under-limit", termLruVictim(["a", "b"], {}, null, 4), null);
const last = {a: 1, b: 5, c: 3};
check("victim-oldest", termLruVictim(["a", "b", "c"], last, null, 2), "a");
check("victim-protects-active", termLruVictim(["a", "b", "c"], last, "c", 2), "a");
check("victim-only-protected", termLruVictim(["c"], last, "c", 0), null);
check("victim-unknown-used", termLruVictim(["x", "y"], {}, null, 1), "x");
console.log("termsession OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("termsession OK", result.stdout)


@unittest.skipUnless(__import__("shutil").which("node"), "node is required")
class TermCloseReasonTest(unittest.TestCase):
    def test_reasons(self):
        import subprocess
        source = (ROOT / "baton").read_text(encoding="utf-8")
        start = "// --- term close reason (shared, testable) ---"
        end = "// --- /term close reason ---"
        block = source[source.index(start) + len(start):source.index(end)]
        script = block + r'''
function check(name, actual, expected) {
  if (actual !== expected) {
    console.error(name + " failed: got " + JSON.stringify(actual));
    process.exit(1);
  }
}
check("normal", termCloseReason(1000), "正常終了");
check("gone", termCloseReason(1001), "サーバー再起動などで切断");
check("abnormal", termCloseReason(1006), "接続が切れました（ネットワーク・サーバー停止）");
check("internal", termCloseReason(1011), "サーバー内部エラー");
check("restart", termCloseReason(1012), "サーバー再起動中");
check("busy", termCloseReason(1013), "使用枠が一杯です（別タブのターミナルを閉じて再接続）");
check("unknown", termCloseReason(4000), "");
console.log("termclosereason OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("termclosereason OK", result.stdout)


class RelayTest(unittest.TestCase):
    def test_output_after_input_is_delivered_without_more_keys(self):
        # 入力の直後に出る出力（コマンド結果）が、次のキー入力を待たずに届くこと。
        # 以前は PTY 出力を1回読んだあとクライアント入力を無条件に待っていたため、
        # 結果が次の打鍵まで届かず「ターミナルが固まった」ように見えていた。
        import select as select_mod
        import socket
        import tempfile
        import threading
        import time

        srv, cli = socket.socketpair()
        real_spawn = baton.spawn_pty
        baton.spawn_pty = lambda directory, argv, cols=80, rows=24: real_spawn(
            tempfile.gettempdir(), ["/bin/sh", "-c", "read x; printf 'GOT-%s' \"$x\""]
        )
        thread = threading.Thread(
            target=baton.run_terminal_session, args=(srv, tempfile.gettempdir(), 80, 24), daemon=True
        )
        try:
            thread.start()
            cli.sendall(masked_frame(0x2, b"hi\n"))
            cli.settimeout(5)
            data = b""
            deadline = time.time() + 5
            while time.time() < deadline and b"GOT-hi" not in data:
                try:
                    chunk = cli.recv(65536)
                except socket.timeout:
                    break
                if not chunk:
                    break
                data += chunk
            self.assertIn(b"GOT-hi", data)
        finally:
            baton.spawn_pty = real_spawn
            try:
                cli.close()
            except OSError:
                pass
            try:
                srv.close()
            except OSError:
                pass
            thread.join(timeout=3)

    def test_probe_reply_order_preserved(self):
        # gh（termenv）の起動時プローブ相当: OSC 11 照会と DSR を送り、
        # 返事の1件目が OSC・2件目が CPR であることを確かめる。
        # 順序が崩れて CPR が先に届くと、gh は残った ESC] を読んで
        # "unexpected escape sequence from terminal" で対話が死ぬ。
        # 中継は xterm.js の返事（別フレームで届く2件）を順序どおり PTY へ書くこと。
        import select as select_mod
        import socket
        import tempfile
        import threading
        import time

        child_code = r'''
import os, select, termios

def read_byte(fd, timeout=5.0):
    r, _, _ = select.select([fd], [], [], timeout)
    if not r:
        raise TimeoutError("timeout")
    data = os.read(fd, 1)
    if not data:
        raise EOFError("eof")
    return data

def read_response(fd):
    b = read_byte(fd)
    while b != b"\x1b":
        b = read_byte(fd)
    out = b + read_byte(fd)
    is_osc = out[1:2] == b"]"
    if out[1:2] not in (b"[", b"]"):
        raise ValueError("bad introducer: %r" % out)
    while True:
        c = read_byte(fd)
        out += c
        if is_osc:
            if c == b"\x07" or out.endswith(b"\x1b"):
                return out, True
        else:
            if c == b"R":
                return out, False
        if len(out) > 25:
            raise ValueError("too long: %r" % out)

def main():
    fd = 0
    attr = termios.tcgetattr(fd)
    raw = termios.tcgetattr(fd)
    raw[3] &= ~(termios.ECHO | termios.ICANON)
    raw[6][termios.VMIN] = 1
    raw[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, raw)
    try:
        os.write(1, b"\x1b]11;?\x1b\\")
        os.write(1, b"\x1b[6n")
        first, first_osc = read_response(fd)
        if not first_osc:
            os.write(1, ("PROBE-FAIL:first-was-cpr:%r\n" % first).encode())
            return
        second, second_osc = read_response(fd)
        if second_osc or not second.endswith(b"R"):
            os.write(1, ("PROBE-FAIL:second-bad:%r\n" % second).encode())
            return
        os.write(1, b"PROBE-OK\n")
    except Exception as e:  # noqa: BLE001 - 診断を出すだけ
        try:
            os.write(1, ("PROBE-FAIL:%r\n" % e).encode())
        except OSError:
            pass
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, attr)

main()
'''

        def decode_server_frames(buf):
            frames = []
            pos = 0
            while len(buf) - pos >= 2:
                length = buf[pos + 1] & 0x7F
                head = 2
                if length == 126:
                    if len(buf) - pos < 4:
                        break
                    length = struct.unpack(">H", buf[pos + 2:pos + 4])[0]
                    head = 4
                elif length == 127:
                    if len(buf) - pos < 10:
                        break
                    length = struct.unpack(">Q", buf[pos + 2:pos + 10])[0]
                    head = 10
                if len(buf) - pos < head + length:
                    break
                frames.append((buf[pos] & 0x0F, buf[pos + head:pos + head + length]))
                pos += head + length
            return frames, buf[pos:]

        with tempfile.TemporaryDirectory() as tmp:
            child_path = os.path.join(tmp, "prober.py")
            with open(child_path, "w", encoding="utf-8") as f:
                f.write(child_code)
            srv, cli = socket.socketpair()
            real_spawn = baton.spawn_pty
            baton.spawn_pty = lambda directory, argv, cols=80, rows=24: real_spawn(
                tmp, [sys.executable, child_path]
            )
            thread = threading.Thread(
                target=baton.run_terminal_session, args=(srv, tmp, 80, 24), daemon=True
            )
            verdict = None
            try:
                thread.start()
                cli.settimeout(1)
                pending = b""
                out_buf = b""
                replied_osc = False
                replied_cpr = False
                deadline = time.time() + 15
                while time.time() < deadline and verdict is None:
                    try:
                        chunk = cli.recv(65536)
                    except socket.timeout:
                        continue
                    if not chunk:
                        break
                    pending += chunk
                    frames, pending = decode_server_frames(pending)
                    for opcode, payload in frames:
                        if opcode != 0x2:
                            continue
                        out_buf += payload
                        if b"PROBE-OK" in out_buf:
                            verdict = "OK"
                            break
                        if b"PROBE-FAIL" in out_buf:
                            verdict = out_buf.decode("utf-8", "replace")[-200:]
                            break
                        # xterm.js 相当: 照会への返事を、来た順に別フレームで返す。
                        if not replied_osc and b"\x1b]11;?" in out_buf:
                            cli.sendall(masked_frame(
                                0x2, b"\x1b]11;rgb:0000/0000/0000\x1b\\"))
                            replied_osc = True
                        if not replied_cpr and b"\x1b[6n" in out_buf:
                            cli.sendall(masked_frame(0x2, b"\x1b[1;1R"))
                            replied_cpr = True
                self.assertEqual(verdict, "OK", verdict)
            finally:
                baton.spawn_pty = real_spawn
                try:
                    cli.close()
                except OSError:
                    pass
                try:
                    srv.close()
                except OSError:
                    pass
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()


class TerminalHeaderButtonTest(unittest.TestCase):
    """利用統計から: ︙メニュー最多はターミナル（4日で17回）→ ヘッダーへ出す。"""

    def test_terminal_is_in_header_actions(self):
        html = baton.index_html()
        actions = html[html.index('<div class="actions">'):]
        actions = actions[:actions.index("</header>")]
        self.assertIn('id="terminal"', actions)
        # ︙メニュー（重複 id にならないように）とモデルの隣に置いたことの確認。
        self.assertIn('id="moremenu"', actions)
        self.assertLess(actions.index('id="terminal"'),
                        actions.index('id="moremenu"'))

    def test_terminal_not_in_menuitems(self):
        html = baton.index_html()
        menu = html[html.index('class="menuitems"'):]
        menu = menu[:menu.index("</details>")]
        self.assertNotIn('id="terminal"', menu)
