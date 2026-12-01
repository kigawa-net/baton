import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)


class ProjectOrderTest(unittest.TestCase):
    def test_apply_order(self):
        projects = [
            {"id": "a", "updated": 3},
            {"id": "b", "updated": 2},
            {"id": "c", "updated": 1},
        ]
        self.assertEqual(
            [p["id"] for p in baton.apply_project_order(projects, ["c", "a"])],
            ["c", "a", "b"],
        )
        self.assertEqual(
            [p["id"] for p in baton.apply_project_order(projects, [])],
            ["a", "b", "c"],
        )

    def test_save_load_roundtrip(self):
        original = baton.ORDER_FILE
        with tempfile.TemporaryDirectory() as directory:
            baton.ORDER_FILE = Path(directory) / "projects-order.json"
            try:
                self.assertEqual(baton.load_project_order(), [])
                baton.save_project_order(["x", "y", 123, None])
                self.assertEqual(baton.load_project_order(), ["x", "y"])
            finally:
                baton.ORDER_FILE = original

    def test_set_project_order_handler(self):
        original = baton.ORDER_FILE
        with tempfile.TemporaryDirectory() as directory:
            baton.ORDER_FILE = Path(directory) / "projects-order.json"
            try:
                handler = object.__new__(baton.Handler)
                result = handler.set_project_order({"ids": ["p1", "p2"]})
                self.assertEqual(result, {"order": ["p1", "p2"]})
                self.assertEqual(baton.load_project_order(), ["p1", "p2"])
                with self.assertRaises(baton.RelayError):
                    handler.set_project_order({"ids": "p1"})
                with self.assertRaises(baton.RelayError):
                    handler.set_project_order({})
            finally:
                baton.ORDER_FILE = original


if __name__ == "__main__":
    unittest.main()
