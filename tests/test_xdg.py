"""XDG ベースディレクトリの尊重: pod と local の opencode が
NFS 共有の HOME 直下の service.json 等を奪い合わない。"""
import importlib.machinery
import importlib.util
import os
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load_fresh(env):
    loader = importlib.machinery.SourceFileLoader("baton_xdg", str(ROOT / "baton"))
    spec = importlib.util.spec_from_loader("baton_xdg", loader)
    mod = importlib.util.module_from_spec(spec)
    clean = {k: v for k, v in os.environ.items()
             if k not in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
                          "BATON_BACKENDS_FILE")}
    clean.update(env)
    with mock.patch.dict(os.environ, clean, clear=True):
        loader.exec_module(mod)
    mod.ROUTING_PERSIST = False  # テストは実ファイルに書かない
    return mod


class XdgTest(unittest.TestCase):
    def test_defaults_without_xdg(self):
        mod = load_fresh({})
        home = pathlib.Path.home()
        self.assertEqual(mod.CONFIG_DIR, home / ".config/baton")
        self.assertEqual(mod.STATE_DIR, home / ".local/state/baton")
        self.assertEqual(mod.SERVICE_FILE, home / ".local/state/opencode/service.json")
        self.assertEqual(mod.BACKENDS_FILE, home / ".config/baton/backends.json")

    def test_xdg_isolates_paths(self):
        with tempfile.TemporaryDirectory() as cfg, tempfile.TemporaryDirectory() as st:
            mod = load_fresh({"XDG_CONFIG_HOME": cfg, "XDG_STATE_HOME": st})
            self.assertEqual(mod.CONFIG_DIR, pathlib.Path(cfg) / "baton")
            self.assertEqual(mod.STATE_DIR, pathlib.Path(st) / "baton")
            self.assertEqual(mod.SERVICE_FILE, pathlib.Path(st) / "opencode/service.json")
            self.assertEqual(mod.BACKENDS_FILE, pathlib.Path(cfg) / "baton/backends.json")
            self.assertEqual(mod.ROUTING_FILE, pathlib.Path(st) / "baton/routing.json")
            self.assertEqual(mod.CONFIG_FILE, pathlib.Path(cfg) / "baton/baton.json")

    def test_upload_dir_follows_xdg_cache(self):
        mod = load_fresh({})
        with tempfile.TemporaryDirectory() as cache:
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": cache}):
                self.assertEqual(mod.upload_dir(),
                                 pathlib.Path(cache) / "baton/uploads")
        with tempfile.TemporaryDirectory() as home:
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": ""}), \
                    mock.patch.object(mod, "HOME", pathlib.Path(home)):
                self.assertEqual(mod.upload_dir(),
                                 pathlib.Path(home) / ".cache/baton/uploads")

    def test_opencode_config_fallback_follows_xdg(self):
        with tempfile.TemporaryDirectory() as cfg:
            mod = load_fresh({"XDG_CONFIG_HOME": cfg})
            mod.oc_request = mock.Mock(side_effect=RuntimeError("no api"))
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": cfg}):
                self.assertEqual(mod.opencode_global_config_path(),
                                 str(pathlib.Path(cfg) / "opencode/opencode.json"))


if __name__ == "__main__":
    unittest.main()
