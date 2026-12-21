"""待ち受けの backlog(既定 5)が小さいと、同時接続の多い UI で接続拒否になる。"""
import importlib.machinery
import importlib.util
import pathlib
import socket
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("baton_backlog", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton_backlog", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class BacklogTest(unittest.TestCase):
    def test_queue_size_is_large(self):
        self.assertGreaterEqual(baton.Server.request_queue_size, 64)

    def test_server_listens_with_it(self):
        server = baton.Server(("127.0.0.1", 0), baton.Handler if hasattr(baton, "Handler") else object)
        try:
            self.assertGreaterEqual(server.request_queue_size, 64)
            self.assertIsInstance(server.socket, socket.socket)
        finally:
            server.server_close()


if __name__ == "__main__":
    unittest.main()
