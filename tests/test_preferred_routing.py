import datetime
import importlib.machinery
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("baton", str(ROOT / "baton"))
spec = importlib.util.spec_from_loader("baton", loader)
baton = importlib.util.module_from_spec(spec)
loader.exec_module(baton)
baton.ROUTING_PERSIST = False

# run-journal の実ファイル（~/.config/baton/run-journal.json）に書かない。
import atexit as _atexit
_TEST_CONFIG_DIR = tempfile.TemporaryDirectory(prefix="baton-test-config-")
_atexit.register(_TEST_CONFIG_DIR.cleanup)
baton.CONFIG_DIR = Path(_TEST_CONFIG_DIR.name)

GLM = "zai-coding-plan/glm-5.3-flash"
GLM_OTHER = "zai-coding-plan/glm-5.4"
GO = "opencode-go/deepseek-v4.1-flash"
MIMO = "xiaomi-token-plan-sgp/mimo-v2.6-flash"
LOCAL = "local/model"

# Z.ai の実際のエラー文面は未確認。5時間枠と週・月枠は下記の書式を仮定する。
ZAI_HOURLY = "Usage limit reached for 5 hour. Your limit will reset at 2026-12-17 01:23:45"
ZAI_WEEKLY_MONTHLY = ("Weekly/Monthly Limit Exhausted. "
                      "Your limit will reset at 2026-12-20 00:00:00")
NOW = datetime.datetime(2026, 12, 16, 12, tzinfo=datetime.timezone.utc).timestamp()
GLM_RESET = int(datetime.datetime(2026, 12, 16, 17, 23, 45,
                                 tzinfo=datetime.timezone.utc).timestamp() * 1000)


def model(key):
    provider, _, model_id = key.partition("/")
    return {"providerID": provider, "id": model_id}


class PreferredRoutingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        directory = Path(tmp.name)
        clock = mock.patch.object(baton.time, "time", return_value=NOW)
        self.addCleanup(clock.stop)
        self.clock = clock.start()
        settings = mock.patch.multiple(
            baton, CONFIG_FILE=directory / "baton.json",
            LEGACY_CONFIG_FILE=directory / "promptd.json", MODELS_FILE=directory / "models.json",
            _limit_state={"providers": {}, "models": {}}, _avoid_until={}, AUTO_RETURN={},
            _limit_checked_at=NOW, _limit_cache={"at": 0.0, "limits": None}, ASYNC_WATCH={},
            oc_request=self.oc_request, opencode_usage_limits=lambda: None,
        )
        self.addCleanup(settings.stop)
        settings.start()
        self.models = [{**model(key), "cost": [{"input": price, "output": 0}]}
                       for price, key in enumerate((MIMO, LOCAL, GO, GLM, GLM_OTHER))]
        self.sessions = {"ses_1": MIMO}
        self.switches = []
        self.sends = []
        self.errors = {}
        self.switch_error = None
        self.handler = object.__new__(baton.Handler)
        self.handler.server = SimpleNamespace(directory=str(directory))

    def oc_request(self, method, path, body=None, timeout=120):
        if path == "/api/model":
            return {"data": self.models}
        if path == "/api/config":
            return []
        if path == "/api/session/active":
            return {"data": {}}
        if path.startswith("/api/session?"):
            return {"data": [{"id": sid} for sid in self.sessions]}
        _, _, _, sid, *parts = path.split("/")
        current = self.sessions[sid]
        if method == "GET" and not parts:
            return {"data": {"model": model(current)}}
        if method == "GET" and parts == ["message?limit=1&order=desc"]:
            return {"data": []}
        if method == "POST" and parts == ["model"]:
            if self.switch_error:
                raise self.switch_error
            target = body["model"]
            self.sessions[sid] = f"{target['providerID']}/{target['id']}"
            self.switches.append(self.sessions[sid])
            return {"data": {}}
        if method == "POST" and parts == ["prompt"]:
            self.sends.append(current)
            if current in self.errors:
                raise baton.RelayError(self.errors[current], 429)
            return {"data": {"id": "msg_1"}}
        self.fail(f"unexpected request: {method} {path}")

    def settings(self, preferred, **routing):
        baton.CONFIG_FILE.write_text(json.dumps({"routing": {"preferred": preferred, **routing}}),
                                     encoding="utf-8")

    def allow(self, *keys, disabled=()):
        baton.MODELS_FILE.write_text(json.dumps({"allow": keys, "disabled": disabled}),
                                     encoding="utf-8")

    def prompt(self):
        return self.handler.prompt({"sessionID": "ses_1", "text": "hi"})

    def test_prompt_routes_healthy_session_and_keeps_preferred_model(self):
        self.settings([GLM, GO])
        self.allow(MIMO, GO, GLM)
        self.assertEqual(self.prompt()["modelSwitched"], {
            "from": MIMO, "to": GLM, "reason": "preferred", "rule": "routing",
            "retryAt": 0, "retryAfterMs": 0,
        })
        self.assertIsNone(self.prompt()["modelSwitched"])
        self.assertEqual(self.sends, [GLM, GLM])
        self.assertEqual(self.switches, [GLM])

    def test_unmanaged_session_stays_on_local_model(self):
        self.settings([GLM], scope="managed")
        self.allow(GLM)
        self.sessions["ses_1"] = LOCAL
        self.assertIsNone(self.prompt()["modelSwitched"])
        self.assertEqual(self.sends, [LOCAL])

    def test_candidates_skip_disallowed_disabled_limited_and_avoided_models(self):
        self.settings([LOCAL, GLM_OTHER, GLM, GO, MIMO])
        self.allow(GLM_OTHER, GLM, GO, MIMO, disabled=[GLM_OTHER])
        baton._limit_state["models"][GLM] = GLM_RESET
        baton.note_avoid(*GO.split("/", 1))
        self.assertIsNone(self.prompt()["modelSwitched"])
        self.assertEqual(self.sends, [MIMO])
        self.clock.return_value += baton.AVOID_BLOCK_MS / 1000
        self.assertEqual(self.prompt()["modelSwitched"]["to"], GO)

    def test_model_can_change_within_same_provider(self):
        self.settings([GLM])
        self.sessions["ses_1"] = GLM_OTHER
        self.assertEqual(self.prompt()["modelSwitched"]["to"], GLM)

    def test_no_session_cap_or_allowlist_required(self):
        self.settings([GLM])
        for number in range(300):
            self.sessions[f"ses_{number}"] = MIMO
            self.assertEqual(baton.switch_if_preferred(f"ses_{number}")["to"], GLM)
        self.assertEqual(len(self.switches), 300)

    def test_unset_and_empty_keep_legacy_routing(self):
        baton._limit_cache.update(at=NOW, limits={"go": {"weekly": {"resetsAt": GLM_RESET}}})
        for setting in (False, True):
            with self.subTest(empty=setting):
                if setting:
                    self.settings([])
                self.sessions["ses_1"] = MIMO
                self.assertEqual(self.prompt()["modelSwitched"]["to"], GO)
                self.assertEqual(baton.fallback_model()["id"], model(MIMO)["id"])

    def test_switch_failure_does_not_stop_prompt(self):
        self.settings([GLM])
        self.switch_error = baton.RelayError("switch unavailable", 503)
        self.assertIsNone(self.prompt()["modelSwitched"])
        self.assertEqual(self.sends, [MIMO])

    def test_fallback_respects_preferred_order_and_keeps_cost_order_for_others(self):
        self.settings([GLM, GO])
        self.allow(LOCAL, MIMO, GO, GLM)
        self.assertEqual(baton.fallback_model(exclude=GLM)["id"], model(GO)["id"])
        self.assertEqual(baton.fallback_model(exclude_provider="opencode-go")["id"], model(GLM)["id"])
        baton._limit_state["providers"] = {"opencode-go": GLM_RESET, "zai-coding-plan": GLM_RESET}
        self.assertEqual(baton.fallback_model()["id"], model(MIMO)["id"])

    def test_quota_after_preferred_switch_retries_then_restores_once(self):
        self.settings([GLM, GLM_OTHER, GO])
        self.errors[GLM] = ZAI_HOURLY
        out = self.prompt()["modelSwitched"]
        self.assertEqual((out["from"], out["to"], out["retryAt"]), (GLM, GO, GLM_RESET))
        self.assertEqual(self.sends, [GLM, GO])
        self.assertTrue(baton.is_model_limited(*GLM_OTHER.split("/", 1)))
        self.assertIsNone(self.prompt()["modelSwitched"])
        self.errors.clear()
        self.clock.return_value = GLM_RESET / 1000
        self.assertEqual(self.prompt()["modelSwitched"]["reason"], "restored")
        self.assertIsNone(self.prompt()["modelSwitched"])
        self.assertEqual(self.switches, [GLM, GO, GLM])

    def expired_return(self, from_key, to_key):
        baton.AUTO_RETURN["ses_1"] = {"from": from_key, "to": to_key,
                                      "until": int(NOW * 1000) - 1000,
                                      "at": NOW}

    def test_expired_limit_does_not_detour_through_non_preferred_original(self):
        # 非優先モデル（MIMO）が上限になって GLM へ逃がしたあと、MIMO の解除で
        # 戻すとその送信だけ MIMO を使い、次の送信でまた GLM へ寄せられる。
        # 無駄な1往復を作らず、記録を捨てて優先ルーティングに任せる。
        self.settings([GLM, GO])
        self.allow(MIMO, GO, GLM)
        self.sessions["ses_1"] = GLM
        self.expired_return(MIMO, GLM)
        out = self.prompt()
        self.assertIsNone(out["modelSwitched"])
        self.assertEqual(self.sends, [GLM])
        self.assertEqual(self.switches, [])
        self.assertNotIn("ses_1", baton.AUTO_RETURN)

    def test_expired_limit_hands_over_to_preferred_in_same_prompt(self):
        # 元モデルも優先外で、優先候補の先頭が現在と違うときは、同じ送信で
        # 優先候補へ切り替える（元モデルへ戻してから翌回また切り替えない）。
        self.settings([GO, GLM])
        self.allow(MIMO, GO, GLM)
        self.sessions["ses_1"] = GLM
        self.expired_return(MIMO, GLM)
        out = self.prompt()
        self.assertEqual(out["modelSwitched"]["reason"], "preferred")
        self.assertEqual(out["modelSwitched"]["to"], GO)
        self.assertEqual(self.sends, [GO])
        self.assertEqual(self.switches, [GO])
        self.assertNotIn("ses_1", baton.AUTO_RETURN)

    def test_expired_limit_does_not_restore_avoided_model(self):
        # 解除期限が来ても、そのモデルが一時回避中（ブロック等）なら戻さない。
        # 記録は残し、回避が解けたら戻す。
        self.settings([GLM])
        self.allow(MIMO, GLM)
        self.sessions["ses_1"] = MIMO
        self.expired_return(GLM, MIMO)
        baton.note_avoid(*GLM.split("/", 1))
        out = self.prompt()
        self.assertIsNone(out["modelSwitched"])
        self.assertEqual(self.sends, [MIMO])
        self.assertEqual(self.switches, [])
        self.assertIn("ses_1", baton.AUTO_RETURN)

    def test_retargeting_keeps_pending_auto_return(self):
        self.settings([GLM, GO])
        self.sessions["ses_1"] = GLM
        baton._limit_state["models"].update({GLM: GLM_RESET, GO: int(NOW * 1000) + 500})
        self.assertEqual(self.prompt()["modelSwitched"]["to"], MIMO)
        self.clock.return_value = NOW + 1
        self.assertEqual(self.prompt()["modelSwitched"]["to"], GO)
        self.assertEqual(baton.AUTO_RETURN["ses_1"]["to"], GO)
        self.assertIsNone(self.prompt()["modelSwitched"])
        self.clock.return_value = GLM_RESET / 1000
        self.assertEqual(self.prompt()["modelSwitched"]["reason"], "restored")
        self.assertNotIn("ses_1", baton.AUTO_RETURN)
        self.assertIsNone(self.prompt()["modelSwitched"])
        self.assertEqual(self.switches, [MIMO, GO, GLM])

    def test_failed_retry_is_recorded_for_the_next_prompt(self):
        self.settings([GLM, GO, MIMO])
        self.errors.update({GLM: ZAI_HOURLY, GO: "quota exhausted"})
        with self.assertRaises(baton.RelayError):
            self.prompt()
        self.assertEqual(self.sends, [GLM, GO])
        self.assertTrue(baton.is_model_limited(*GO.split("/", 1)))
        self.assertEqual(self.prompt()["modelSwitched"]["to"], MIMO)
        self.assertEqual(self.sends, [GLM, GO, MIMO])

    def test_prompt_acceptance_does_not_clear_zai_plan_limit(self):
        self.sessions["ses_1"] = GLM
        baton.note_limit_text(ZAI_HOURLY, "zai-coding-plan", "glm-5.4")
        self.handler.note_model_ok("ses_1")
        self.assertEqual(baton.limit_until("zai-coding-plan"), GLM_RESET)

    def test_alibaba_token_plan_quota_is_a_limit_until_its_reset(self):
        # 実際の文面（2026-12-30）。NOW は12月なので、年の無い 01-22 は翌年。
        text = ("Your token-plan 1-month quota has been exhausted. "
                "The quota will reset at 01-22 16:00:00 UTC.")
        reset = int(datetime.datetime(2027, 1, 22, 16,
                                      tzinfo=datetime.timezone.utc).timestamp() * 1000)
        self.assertTrue(baton.looks_like_limit(text, for_routing=True))
        self.assertEqual(baton._parse_reset_ms(text), reset)
        january = int(datetime.datetime(2027, 1, 5,
                                        tzinfo=datetime.timezone.utc).timestamp() * 1000)
        self.assertEqual(baton._parse_reset_ms(text, january), reset)
        # 解除の直後に読んでも、翌年の日付にしない。
        self.assertEqual(baton._parse_reset_ms(text, reset + 60_000), reset)
        self.assertTrue(baton.note_limit_text(
            text, "alibaba-token-plan", "deepseek-v4.1-flash", "provider.quota"))
        self.assertEqual(baton.limit_until("alibaba-token-plan", "qwen3.8-flash"), reset)
        # 送信の受理は解除の証拠にしない（429 は推論の実行中に出る）。
        self.sessions["ses_1"] = "alibaba-token-plan/deepseek-v4.1-flash"
        self.handler.note_model_ok("ses_1")
        self.assertEqual(baton.limit_until("alibaba-token-plan"), reset)

    def test_reset_without_year_ignores_impossible_dates(self):
        self.assertEqual(baton._parse_reset_ms("will reset at 13-40 16:00:00 UTC"), 0)

    def test_assumed_zai_messages_mark_provider_until_utc_plus_eight_reset(self):
        weekly_reset = int(datetime.datetime(2026, 12, 19, 16,
                                            tzinfo=datetime.timezone.utc).timestamp() * 1000)
        for message, reset, etype in ((ZAI_HOURLY, GLM_RESET, "provider.model-budget-limit"),
                                     (ZAI_WEEKLY_MONTHLY, weekly_reset, "")):
            with self.subTest(message=message):
                self.assertTrue(baton.looks_like_limit(message))
                self.assertEqual(baton._parse_reset_ms(message), reset)
                self.assertTrue(baton.note_limit_text(message, "zai-coding-plan", "glm-5.3-flash", etype))
                self.assertEqual(baton.limit_until("zai-coding-plan", "glm-5.4"), reset)
        self.assertEqual(baton._parse_reset_ms("Your limit resets at 2026-12-16T17:23:45Z"), GLM_RESET)
        self.assertEqual(baton._parse_reset_ms("Your limit resets at 2026-12-17T01:23:45+08:00"), GLM_RESET)

    def test_zai_request_rate_limit_is_two_minutes_and_model_only(self):
        self.settings([GLM, GLM_OTHER, GO])
        self.errors[GLM] = "Rate limit reached for requests"
        self.assertEqual(self.prompt()["modelSwitched"]["to"], GLM_OTHER)
        self.assertEqual(self.sends, [GLM, GLM_OTHER])
        self.assertEqual(baton.limit_state(), {"providers": {}, "models": {GLM: int(NOW * 1000) + 120_000}})
        self.clock.return_value = NOW + 120
        self.assertFalse(baton.limits_active())


class SpreadRoutingTest(PreferredRoutingTest):
    """routing.spread: 優先候補をセッションへ分散させる（優先度比例）。

    既定（無効）は従来どおり使える先頭の候補へ寄せる。有効なときは
    スロットをプロバイダ単位で作り、セッションIDのハッシュで決めた
    優先度比例（1/2, 1/4, 1/8...）の位置から順に使える候補を探す。
    同じセッションは常に同じ位置から始まり、上限中の候補は飛ばす。
    """

    def prompt_session(self, sid):
        return self.handler.prompt({"sessionID": sid, "text": "hi"})

    def slot_of(self, sid, count):
        return baton._spread_start(sid, count)

    def test_default_keeps_first_usable(self):
        self.settings([GLM, GO, MIMO])
        self.assertEqual(self.prompt()["modelSwitched"]["to"], GLM)

    def test_spread_assigns_each_session_its_slot(self):
        self.settings([GLM, GO, MIMO], spread=True)
        # 3プロバイダのスロット。ses_1=0, ses_6=1, ses_3=2（決定的）。
        for sid, slot in (("ses_1", 0), ("ses_6", 1), ("ses_3", 2)):
            self.assertEqual(self.slot_of(sid, 3), slot)
            self.sessions[sid] = LOCAL  # preferred 外から始めて切り替えを確認
        out1 = self.prompt_session("ses_1")["modelSwitched"]
        out6 = self.prompt_session("ses_6")["modelSwitched"]
        out3 = self.prompt_session("ses_3")["modelSwitched"]
        self.assertEqual(out1["to"], GLM)
        self.assertEqual(out6["to"], GO)
        self.assertEqual(out3["to"], MIMO)

    def test_spread_is_stable_across_sends(self):
        self.settings([GLM, GO, MIMO], spread=True)
        first = self.prompt()["modelSwitched"]
        self.assertEqual(first["to"], GLM)  # ses_1 はスロット0
        self.assertIsNone(self.prompt()["modelSwitched"])

    def test_spread_skips_limited_slot(self):
        self.settings([GLM, GO, MIMO], spread=True)
        # ses_1 はスロット0（zai）。スロット0を上限にして次へ逃がす。
        self.sessions["ses_1"] = LOCAL
        baton._limit_state["providers"]["zai-coding-plan"] = int((NOW + 86400) * 1000)
        self.assertEqual(self.prompt()["modelSwitched"]["to"], GO)

    def test_spread_renormalizes_weights_among_available_slots(self):
        # 先頭プロバイダが上限のとき、残った枠で重みを再正規化する。
        # 外した枠の重みを次の枠へ全部乗せると1社に集中して早く上限に当たる
        # （2027-01-02 実測: alibaba 上限後に zai へ 86% 集中）。
        self.settings([GLM, GO, MIMO], spread=True)
        baton._limit_state["providers"]["zai-coding-plan"] = int((NOW + 86400) * 1000)
        counts = {GO: 0, MIMO: 0}
        total = 0
        for i in range(600):
            sid = f"ses_renorm_{i}"
            self.sessions[sid] = LOCAL
            out = self.prompt_session(sid)["modelSwitched"]
            if out and out["to"] in counts:
                counts[out["to"]] += 1
                total += 1
        self.assertEqual(total, 600)
        # 残り2枠: 先頭の opencode-go 2/3、次の xiaomi 1/3。
        self.assertAlmostEqual(counts[GO] / total, 2 / 3, delta=0.06)
        self.assertAlmostEqual(counts[MIMO] / total, 1 / 3, delta=0.06)

    def test_limited_switch_distributes_by_spread_slots(self):
        # 上限で逃がす最初の切り替え（switch_if_limited → fallback_model）も
        # spread 順に従い、残った枠へ分散する。
        self.settings([GLM, GO, MIMO], spread=True)
        baton._limit_state["providers"]["zai-coding-plan"] = int((NOW + 86400) * 1000)
        counts = {GO: 0, MIMO: 0}
        total = 0
        for i in range(600):
            sid = f"ses_limspread_{i}"
            self.sessions[sid] = GLM  # 上限中のモデルから逃がす
            self.prompt_session(sid)
            target = self.sessions[sid]
            if target in counts:
                counts[target] += 1
                total += 1
        self.assertEqual(total, 600)
        self.assertAlmostEqual(counts[GO] / total, 2 / 3, delta=0.06)
        self.assertAlmostEqual(counts[MIMO] / total, 1 / 3, delta=0.06)

    def test_fallback_model_respects_spread_order(self):
        self.settings([GLM, GO, MIMO], spread=True)
        baton._limit_state["providers"]["zai-coding-plan"] = int((NOW + 86400) * 1000)
        slot = baton._spread_start("ses_1", 2)
        expected = GO if slot == 0 else MIMO
        alt = baton.fallback_model(exclude=GLM, session_id="ses_1")
        self.assertEqual(f"{alt['providerID']}/{alt['id']}", expected)

    def test_spread_returns_none_when_all_slots_unavailable(self):
        self.settings([GLM, GO, MIMO], spread=True)
        self.sessions["ses_1"] = LOCAL
        for provider in ("zai-coding-plan", "opencode-go",
                         "xiaomi-token-plan-sgp"):
            baton._limit_state["providers"][provider] = int((NOW + 86400) * 1000)
        self.assertIsNone(self.prompt()["modelSwitched"])

    def test_spread_dedupes_same_provider(self):
        # zai の glm-5.3 と glm-5.4 は同じ枠（1スロット）。zai のスロットは
        # glm-5.3 が使えるなら glm-5.3 が先に選ばれ、glm-5.4 は代替。
        self.settings([GLM, GLM_OTHER, GO], spread=True)
        self.sessions["ses_1"] = MIMO
        self.assertEqual(self.prompt()["modelSwitched"]["to"], GLM)
        # ses_3 は2スロット時のスロット1 = opencode-go。
        self.sessions["ses_3"] = MIMO
        self.assertEqual(self.prompt_session("ses_3")["modelSwitched"]["to"], GO)

    def test_spread_weights_prefer_head(self):
        # セッションを増やすと先頭スロットほど多く割り当たる（1/2, 1/4, 1/8...）。
        counts = {0: 0, 1: 0, 2: 0}
        for i in range(2000):
            counts[baton._spread_start(f"ses_{i}", 3)] += 1
        total = sum(counts.values())
        self.assertAlmostEqual(counts[0] / total, 4 / 7, delta=0.04)
        self.assertAlmostEqual(counts[1] / total, 2 / 7, delta=0.04)
        self.assertAlmostEqual(counts[2] / total, 1 / 7, delta=0.04)

    def test_spread_off_when_config_invalid(self):
        # spread の型が不正でも従来どおり動く（壊れた設定で送れないままにしない）。
        baton.CONFIG_FILE.write_text(
            json.dumps({"routing": {"preferred": [GLM, GO, MIMO], "spread": "yes"}}),
            encoding="utf-8")
        self.assertFalse(baton.routing_spread())
        self.assertEqual(self.prompt()["modelSwitched"]["to"], GLM)
