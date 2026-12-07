import importlib.machinery
import importlib.util
import os
import struct
import unittest
from pathlib import Path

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


class VendorTest(unittest.TestCase):
    def test_embedded(self):
        self.assertGreater(len(baton.XTERM_JS), 100000)
        self.assertIn("Terminal", baton.XTERM_JS)
        self.assertIn(".xterm", baton.XTERM_CSS)
        self.assertIn("FitAddon", baton.FIT_JS)

    def test_html_wiring(self):
        html = baton.index_html()
        for needle in ("/vendor/xterm.js", "/vendor/xterm.css", "/vendor/fit.js",
                       'id="termbox"', 'id="terminal"', "/terminal/ws", "composerbox"):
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


if __name__ == "__main__":
    unittest.main()
