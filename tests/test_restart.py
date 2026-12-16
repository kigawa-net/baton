import importlib.machinery
import importlib.util
import os
import socket as socket_module
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock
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


def make_server():
    server = baton.Server(("127.0.0.1", 0), baton.Handler)
    server.token = ""
    server.require_email = ""
    server.oidc = None
    server.cors = set()
    server.directory = "/tmp"
    return server


def listening_socket():
    """待ち受け済みのソケット（fd 引き継ぎのテスト用）。"""
    sock = socket_module.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(5)
    return sock


def serve_in_background(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


def wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


class DrainTest(unittest.TestCase):
    """処理中リクエストの完了待ち（drain）。"""

    def test_drain_returns_immediately_when_idle(self):
        self.assertTrue(baton.drain_requests(0.1))

    def test_drain_waits_until_inflight_leaves(self):
        baton.inflight_enter()
        try:
            self.assertFalse(baton.drain_requests(0.05))
        finally:
            baton.inflight_leave()
        self.assertTrue(baton.drain_requests(0.05))

    def test_count_enter_and_leave(self):
        self.assertEqual(baton.inflight_count(), 0)
        baton.inflight_enter()
        baton.inflight_enter()
        self.assertEqual(baton.inflight_count(), 2)
        baton.inflight_leave()
        baton.inflight_leave()
        self.assertEqual(baton.inflight_count(), 0)


class AdoptSocketTest(unittest.TestCase):
    """exec 引き継ぎ・socket activation で渡されたソケットの採用。"""

    def test_server_uses_adopted_socket(self):
        src = listening_socket()
        name = src.getsockname()
        fd = src.detach()
        server = baton.Server(("127.0.0.1", 0), baton.Handler,
                              sock=socket_module.socket(fileno=fd))
        self.addCleanup(server.server_close)
        self.assertTrue(server.adopted)
        self.assertEqual(server.server_address, name)
        self.assertEqual(server.server_port, name[1])

    def test_http_request_works_on_adopted_socket(self):
        src = listening_socket()
        name = src.getsockname()
        fd = src.detach()
        server = baton.Server(("127.0.0.1", 0), baton.Handler,
                              sock=socket_module.socket(fileno=fd))
        server.token = ""
        server.require_email = ""
        server.oidc = None
        server.cors = set()
        server.directory = "/tmp"
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        serve_in_background(server)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(
                f"http://127.0.0.1:{name[1]}/__no_such_path__", timeout=5)
        self.assertEqual(caught.exception.code, 404)


class ListenServerTest(unittest.TestCase):
    """BATON_LISTEN_FD / LISTEN_FDS からの待ち受けソケット採用。"""

    def tearDown(self):
        os.environ.pop("BATON_LISTEN_FD", None)

    def test_uses_baton_listen_fd(self):
        src = listening_socket()
        name = src.getsockname()
        fd = src.detach()
        with mock.patch.dict(os.environ, {"BATON_LISTEN_FD": str(fd)}):
            server = baton.listen_server("127.0.0.1", 1)
        self.addCleanup(server.server_close)
        self.assertTrue(server.adopted)
        self.assertEqual(server.server_address[1], name[1])
        # 採用に使った環境変数は掃除する（子プロセスに漏れない）
        self.assertNotIn("BATON_LISTEN_FD", os.environ)

    def test_uses_systemd_socket_activation(self):
        # fd 3 を実ソケットに差し替えるのはテストプロセスで危険なので、
        # 採用関数を差し替えて「fd 3 を採用しようとする」ことだけ確かめる。
        with mock.patch.dict(os.environ, {"LISTEN_PID": str(os.getpid()),
                                          "LISTEN_FDS": "1"}), \
             mock.patch.object(baton, "adopt_listen_socket") as adopt:
            adopt.return_value = None  # 採用失敗 → 通常の bind にフォールバック
            server = baton.listen_server("127.0.0.1", 0)
            self.addCleanup(server.server_close)
            adopt.assert_called_once_with(3)
            self.assertFalse(server.adopted)
            self.assertNotIn("LISTEN_FDS", os.environ)
            self.assertNotIn("LISTEN_PID", os.environ)

    def test_ignores_other_process_listen_fds(self):
        with mock.patch.dict(os.environ, {"LISTEN_PID": str(os.getpid() + 1),
                                          "LISTEN_FDS": "1"}), \
             mock.patch.object(baton, "adopt_listen_socket") as adopt:
            server = baton.listen_server("127.0.0.1", 0)
            self.addCleanup(server.server_close)
            adopt.assert_not_called()

    def test_falls_back_to_bind_on_bad_fd(self):
        with mock.patch.dict(os.environ, {"BATON_LISTEN_FD": "999999"}):
            server = baton.listen_server("127.0.0.1", 0)
        self.addCleanup(server.server_close)
        self.assertFalse(server.adopted)
        self.assertEqual(server.server_address[0], "127.0.0.1")  # 新規 bind できた


class RestartFlowTest(unittest.TestCase):
    """更新時の graceful な再起動。"""

    def setUp(self):
        baton.SERVER_STATE["restart"] = False
        baton.SERVER_STATE["server"] = None

    def tearDown(self):
        baton.SERVER_STATE["restart"] = False
        baton.SERVER_STATE["server"] = None
        os.environ.pop("BATON_LISTEN_FD", None)

    def test_finish_server_normal_closes_socket(self):
        server = make_server()
        ok = baton.finish_server(server)
        self.assertTrue(ok)
        self.assertEqual(server.socket.fileno(), -1)  # 閉じられた

    def test_finish_server_restart_hands_over_socket(self):
        server = make_server()
        baton.SERVER_STATE["restart"] = True
        fd = server.socket.fileno()
        with mock.patch.object(baton.os, "execv") as mexec:
            ok = baton.finish_server(server)
        self.assertTrue(ok)
        mexec.assert_called_once()
        argv = mexec.call_args[0][1]
        self.assertEqual(argv[0], baton.sys.executable)
        self.assertEqual(argv[1], str(baton.installed_path()))
        # exec に備えてソケットは開いたまま・継承可能・fd 番号を引き渡す
        self.assertEqual(server.socket.fileno(), fd)
        self.assertTrue(os.get_inheritable(fd))
        self.assertEqual(os.environ.get("BATON_LISTEN_FD"), str(fd))
        server.server_close()  # 明示的に閉じる（addCleanup は冪等）

    def test_graceful_restart_stops_accepting_and_execs(self):
        server = make_server()
        baton.SERVER_STATE["server"] = server
        thread = serve_in_background(server)
        with mock.patch.object(baton.os, "execv") as mexec:
            baton.graceful_restart(0)
            self.assertTrue(wait_until(lambda: not thread.is_alive()),
                            "serve_forever が戻らない")
            self.assertTrue(baton.SERVER_STATE["restart"])
            # main スレッド相当: 戻ったら exec で置き換わる
            ok = baton.finish_server(server)
            self.assertTrue(ok)
            mexec.assert_called_once()
            server.server_close()  # 明示的に閉じる（addCleanup は冪等）

    def test_sigterm_handler_stops_accepting(self):
        server = make_server()
        baton.SERVER_STATE["server"] = server
        thread = serve_in_background(server)
        baton._sigterm_graceful(baton.signal.SIGTERM, None)
        self.assertTrue(wait_until(lambda: not thread.is_alive()),
                        "SIGTERM で serve_forever が戻らない")
        self.assertTrue(server.shutting_down)
        server.server_close()  # 明示的に閉じる（addCleanup は冪等）

    def test_sigterm_without_server_restores_default(self):
        baton.SERVER_STATE["server"] = None
        with mock.patch.object(baton.signal, "signal") as msig, \
             mock.patch.object(baton.os, "kill") as mkill:
            baton._sigterm_graceful(baton.signal.SIGTERM, None)
        msig.assert_called_once_with(baton.signal.SIGTERM, baton.signal.SIG_DFL)
        mkill.assert_called_once()

    def test_graceful_restart_skips_when_shutting_down(self):
        # systemctl stop と更新の再起動が重なったら再起動しない
        # （stop が進む。次の起動時に自動更新が取り込む）。
        server = make_server()
        baton.SERVER_STATE["server"] = server
        server.shutting_down = True
        with mock.patch.object(baton.os, "execv") as mexec:
            baton.graceful_restart(0)
            time.sleep(0.2)  # _run スレッドの判定が終わるのを待つ
        self.assertFalse(baton.SERVER_STATE["restart"])
        mexec.assert_not_called()


class InflightTest(unittest.TestCase):
    """HTTP リクエストの処理中だけカウントされる。"""

    def test_count_returns_to_zero_after_request(self):
        server = make_server()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        serve_in_background(server)
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(
                f"http://127.0.0.1:{server.server_port}/__no_such_path__", timeout=5)
        self.assertTrue(wait_until(lambda: baton.inflight_count() == 0),
                        "リクエスト完了後も in-flight が残っている")
        self.assertEqual(baton.inflight_count(), 0)

    def test_unsent_request_connection_is_not_counted(self):
        # 接続済みで要求行をまだ送っていない接続は idle 扱い。
        # 処理中リクエストの完了待ち（drain）が接続待ちで止まらないことを確かめる。
        server = make_server()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        serve_in_background(server)
        conn = socket_module.create_connection(
            ("127.0.0.1", server.server_port), timeout=5)
        self.addCleanup(conn.close)
        self.assertTrue(wait_until(lambda: baton.inflight_count() == 0))
        time.sleep(0.2)  # 接続の受付と要求行の読み待ちが進むのを待つ
        self.assertEqual(baton.inflight_count(), 0)
        # idle の間もサーバーは普通に応答する
        request = (f"GET /__no_such_path__ HTTP/1.0\r\n"
                   f"Host: 127.0.0.1:{server.server_port}\r\n\r\n")
        conn.sendall(request.encode())
        self.assertTrue(wait_until(lambda: b"404" in self._drain(conn)),
                        "応答が返らない")

    @staticmethod
    def _drain(conn):
        conn.settimeout(0.5)
        chunks = b""
        try:
            while True:
                part = conn.recv(65536)
                if not part:
                    break
                chunks += part
        except socket_module.timeout:
            pass
        return chunks


if __name__ == "__main__":
    unittest.main()
