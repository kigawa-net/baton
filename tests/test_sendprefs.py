import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "baton").read_text(encoding="utf-8")
START = "// --- send prefs (shared, testable) ---"
END = "// --- /send prefs ---"


def block():
    return SOURCE[SOURCE.index(START) + len(START):SOURCE.index(END)]


@unittest.skipUnless(shutil.which("node"), "node is required")
class SendPrefsTest(unittest.TestCase):
    def test_pure_helpers(self):
        script = block() + r'''
function check(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) { console.error(name + " failed: got " + a + " want " + e); process.exit(1); }
}
function memStore(data) {
  return {
    data: Object.assign({}, data),
    getItem(k) { return this.data[k] === undefined ? null : this.data[k]; },
    setItem(k, v) { this.data[k] = String(v); },
    removeItem(k) { delete this.data[k]; },
  };
}
check("empty", loadDeliveryPref(memStore({})), "");
check("steer", loadDeliveryPref(memStore({"baton-delivery": "steer"})), "steer");
check("queue", loadDeliveryPref(memStore({"baton-delivery": "queue"})), "queue");
check("invalid", loadDeliveryPref(memStore({"baton-delivery": "blast"})), "");
let st = memStore({});
saveDeliveryPref(st, "steer");
check("save", st.data["baton-delivery"], "steer");
saveDeliveryPref(st, "");
check("clear", st.data["baton-delivery"], undefined);
saveDeliveryPref(st, "blast");
check("invalid-no-save", st.data["baton-delivery"], undefined);
console.log("sendprefs OK");
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("sendprefs OK", result.stdout)


class SendPrefsWiringTest(unittest.TestCase):
    def test_wiring(self):
        # 送り方の選択を記憶し、起動時に復元する。
        self.assertIn("function loadDeliveryPref(storage)", SOURCE)
        self.assertIn("function saveDeliveryPref(storage, value)", SOURCE)
        self.assertIn("baton-delivery", SOURCE)
        self.assertIn('if (id === "delivery") saveDeliveryPref(localStorage, el.value);', SOURCE)
        self.assertIn('$("delivery").value = loadDeliveryPref(localStorage);', SOURCE)


if __name__ == "__main__":
    unittest.main()
