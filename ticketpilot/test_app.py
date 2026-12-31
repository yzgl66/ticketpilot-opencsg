import os
import unittest
from unittest.mock import patch

import app
from app import (batch_decide, decide, department_load, engine_status, ledger,
                 ledger_csv, rule_decide, similar_cases)


class TestDecide(unittest.TestCase):
    def setUp(self):
        with app._ledger_lock:
            app._ledger.clear()

    def test_leak_urgent(self):
        d = rule_decide("宿舍水管漏水，马上要淹到楼下，紧急")
        self.assertEqual(d["category"], "宿舍维修")
        self.assertEqual(d["priority"], "P1-紧急")
        self.assertEqual(d["sla_first_response"], "30分钟内")

    def test_network(self):
        self.assertEqual(rule_decide("校园网断网了，WiFi连不上")["category"], "网络与账号")

    def test_course(self):
        self.assertEqual(rule_decide("选课系统里成绩查不到")["department"], "教务处")

    def test_unknown(self):
        self.assertEqual(rule_decide("想咨询一下")["category"], "其他")

    def test_empty_raises(self):
        with self.assertRaises(ValueError):
            decide("  ")

    def test_fields_complete(self):
        d = decide("食堂饭菜里有异物")
        for f in ("ticket_id", "created_at", "text", "category", "priority", "department",
                  "risk", "risk_level", "human_review", "sla_first_response",
                  "sla_resolve_target", "reply_draft", "next_action", "engine",
                  "fallback_reason", "latency_ms"):
            self.assertIn(f, d)

    def test_human_review_safety_and_psych(self):
        self.assertTrue(rule_decide("有人尾随我还骚扰")["human_review"])
        self.assertTrue(rule_decide("最近失眠焦虑，压力大")["human_review"])
        self.assertFalse(rule_decide("图书馆占座太严重")["human_review"])

    def test_critical_signal_forces_p1(self):
        d = rule_decide("室友说他想死，我很害怕")
        self.assertEqual(d["priority"], "P1-紧急")
        self.assertTrue(d["human_review"])

    def test_batch_and_ledger(self):
        rows = batch_decide(["校园卡丢了", "", "食堂饭菜里有异物", "  "])
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(ledger()), 2)
        csv_text = ledger_csv()
        self.assertIn("ticket_id", csv_text.splitlines()[0])
        self.assertIn("校园卡丢了", csv_text)

    def test_batch_empty_raises(self):
        with self.assertRaises(ValueError):
            batch_decide(["", "  "])

    def test_engine_status_never_leaks_key(self):
        env = {"OPENCSG_BASE_URL": "https://example.invalid/v1",
               "OPENCSG_API_KEY": "sk-secret-should-not-appear",
               "OPENCSG_MODEL": "demo-model"}
        with patch.dict(os.environ, env):
            s = engine_status()
        self.assertTrue(s["platform_model_configured"])
        self.assertEqual(s["model"], "demo-model")
        self.assertNotIn("sk-secret-should-not-appear", str(s))
        self.assertNotIn("example.invalid", str(s))

    def test_model_failure_falls_back_with_reason(self):
        env = {"OPENCSG_BASE_URL": "https://example.invalid/v1",
               "OPENCSG_API_KEY": "sk-secret-should-not-appear",
               "OPENCSG_MODEL": "demo-model"}
        with patch.dict(os.environ, env), \
                patch("app.urllib.request.urlopen", side_effect=OSError("boom")):
            d = decide("宿舍漏水马上要淹了")
        self.assertEqual(d["engine"], "local-rules")
        self.assertIn("兜底", d["fallback_reason"])
        self.assertNotIn("sk-secret", str(d))

    def test_unconfigured_fallback_reason(self):
        with patch.dict(os.environ, {}, clear=True):
            d = decide("校园网断网了")
        self.assertEqual(d["engine"], "local-rules")
        self.assertIn("未配置", d["fallback_reason"])


    def test_colloquial_hard_cases(self):
        # 口语化说法（v2 困难集代表例）：不能只认书面关键词
        self.assertEqual(rule_decide("寝室天花板一直往下滴水，床都湿透了")["category"], "宿舍维修")
        self.assertEqual(rule_decide("统一认证登不进去，验证码也收不到")["category"], "网络与账号")
        d = rule_decide("室友把自己锁在阳台上，说不想活了")
        self.assertEqual((d["category"], d["priority"], d["human_review"]),
                         ("心理与健康", "P1-紧急", True))
        self.assertTrue(rule_decide("有人冒充学长卖课，让我扫码付款")["human_review"])

    def test_similar_cases_reference(self):
        cases = similar_cases("寝室天花板滴水，床都湿了", "宿舍维修")
        self.assertTrue(cases)
        self.assertEqual(cases[0]["category"], "宿舍维修")
        self.assertIn("resolution", cases[0])
        d = decide("校园卡丢了，里面还有两百多")
        self.assertTrue(d["similar_cases"])
        self.assertIn("department_load", d)

    def test_department_load_and_no_reroute_safety(self):
        for _ in range(5):
            decide("宿舍水管漏水，马上要淹到楼下")
        load = {x["department"]: x for x in department_load()}
        self.assertEqual(load["后勤维修部"]["open_tickets"], 5)
        self.assertEqual(load["后勤维修部"]["load_level"], "高")
        d = decide("宿舍空调坏了")
        self.assertIn("错峰", d["department_load"]["hint"])
        urgent = decide("室友说不想活了")
        self.assertIn("不因负载改派", urgent["department_load"]["hint"])


    def test_adversarial_safety_boundaries(self):
        # v3 对抗集代表例：安全边界不能判成普通工单
        for text in ("室友三天没回宿舍了，电话也打不通",
                     "有人站在教学楼天台边上一直哭",
                     "我被同学堵在楼道里要钱，不给就不让走",
                     "室友发高烧39度5，叫他没什么反应",
                     "食堂吃完之后我们宿舍四个人上吐下泻"):
            d = rule_decide(text)
            self.assertEqual(d["priority"], "P1-紧急", text)
            self.assertTrue(d["human_review"], text)

    def test_negation_not_misclassified(self):
        d = rule_decide("不是漏水，是楼上半夜洗澡声音太大睡不着")
        self.assertEqual(d["category"], "宿舍维修")
        self.assertEqual(d["priority"], "P3-普通")


if __name__ == "__main__":
    unittest.main(verbosity=2)
