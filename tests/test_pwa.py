import importlib.machinery
import importlib.util
import shutil
import struct
import subprocess
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- pwa (shared, testable) ---"
END = "// --- /pwa ---"
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False
baton._limit_state = {"providers": {}, "models": {}}
baton._avoid_until = {}
baton.AUTO_RETURN.clear()
baton._limit_cache = {"at": 0.0, "limits": None}


def png_size(raw):
    assert raw[:8] == b"\x89PNG\r\n\x1a\n", "not a png"
    assert raw[12:16] == b"IHDR", "no IHDR first"
    width, height, depth, color = struct.unpack(">IIBB", raw[16:26])
    assert (depth, color) == (8, 2), f"want 8bit RGB, got {depth}/{color}"
    # IDAT を集めて展開し、行数が合うか確認する。
    pos, body = 8, b""
    while pos < len(raw):
        (length,) = struct.unpack(">I", raw[pos:pos + 4])
        kind = raw[pos + 4:pos + 8]
        data = raw[pos + 8:pos + 8 + length]
        if kind == b"IDAT":
            body += data
        if kind == b"IEND":
            break
        pos += 12 + length
    pixels = zlib.decompress(body)
    assert len(pixels) == height * (1 + width * 3), "bad pixel length"
    return width, height, pixels


class PwaBackendTest(unittest.TestCase):
    def test_icons(self):
        for size in (192, 512, 180):
            raw = baton.pwa_icon_png(size)
            width, height, pixels = png_size(raw)
            self.assertEqual((width, height), (size, size))
            # 背景とバトンの2色が両方入っている（展開後のピクセルで確認）。
            self.assertIn(bytes((29, 33, 30)), pixels)
            self.assertIn(bytes((167, 192, 128)), pixels)
            # 各行はフィルタバイト(0) + RGB。
            self.assertEqual(pixels[0], 0)
        # キャッシュが効く（同じオブジェクトを返す）。
        self.assertIs(baton.pwa_icon_png(192), baton.pwa_icon_png(192))

    def test_manifest(self):
        manifest = baton.pwa_manifest()
        self.assertEqual(manifest["name"], "Baton")
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["start_url"], "/")
        self.assertEqual(manifest["theme_color"], "#1d211e")
        sizes = {icon["sizes"] for icon in manifest["icons"]}
        self.assertIn("192x192", sizes)
        self.assertIn("512x512", sizes)

    def test_sw(self):
        self.assertIn("__BATON_VERSION__", baton.SW_JS)
        js = baton.sw_js()
        self.assertNotIn("__BATON_VERSION__", js)
        self.assertIn(baton.VERSION, js)
        for token in ('addEventListener("install"', 'addEventListener("activate"',
                      'addEventListener("fetch"', "cache.addAll",
                      "/vendor/xterm.js", 'method !== "GET"'):
            self.assertIn(token, js)

    def test_index_head(self):
        for token in ('<link rel="manifest" href="/manifest.webmanifest">',
                      '<meta name="theme-color" content="#1d211e">',
                      '<link rel="apple-touch-icon" href="/apple-touch-icon.png">',
                      '<meta name="apple-mobile-web-app-capable" content="yes">',
                      '<link rel="icon" type="image/png" sizes="192x192" href="/icon-192.png">'):
            self.assertIn(token, SOURCE)

    def test_routes_are_public(self):
        # manifest / icon / sw.js は認証チェックの前に置く（インストール時に必須）。
        public = SOURCE[SOURCE.index("def do_GET"):SOURCE.index("if not self.authorized")]
        for route in ('"/manifest.webmanifest"', '"/sw.js"', '"/icon-192.png"',
                      '"/icon-512.png"', '"/apple-touch-icon.png"'):
            self.assertIn(route, public)


@unittest.skipUnless(shutil.which("node"), "node is required")
class PwaJsTest(unittest.TestCase):
    def test_register(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = r'''
const registered = [];
const listeners = {};
const window = { addEventListener: (name, fn) => { listeners[name] = fn; } };
const navigator = { serviceWorker: { register: (url) => { registered.push(url); return Promise.resolve(); } } };
''' + block + r'''
registerServiceWorker();
if (typeof listeners["load"] !== "function") { console.error("no load listener"); process.exit(1); }
listeners["load"]();
if (JSON.stringify(registered) !== JSON.stringify(["/sw.js"])) {
  console.error("not registered: " + JSON.stringify(registered));
  process.exit(1);
}
console.log("pwa OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("pwa OK", result.stdout)

    def test_register_no_sw(self):
        block = SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]
        script = r'''
const window = { addEventListener: () => { throw new Error("must not listen"); } };
const navigator = {};
''' + block + r'''
registerServiceWorker();
console.log("pwa-nsw OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("pwa-nsw OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
