import json, os, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import api_budget


def line(mid, ts, model, **u):
    return json.dumps({"type": "assistant", "timestamp": ts, "message": {"id": mid, "model": model, "usage": u}})


class Budget(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.d, "p", "sub"))
        self.conf = os.path.join(self.d, "conf.json")
        json.dump({"monthly_usd": 200, "periods": [{"from": "2026-11-25T07:15:00Z"}]}, open(self.conf, "w"))
        api_budget.CONF, api_budget.PROJ = self.conf, os.path.join(self.d, "p")

    def test_cost_prices(self):
        u = {"input_tokens": 10**6, "cache_read_input_tokens": 10**6, "output_tokens": 10**6}
        self.assertAlmostEqual(api_budget.cost("claude-opus-5-5", u), 24.2)
        self.assertIsNone(api_budget.cost("unknown-model", u))

    def test_month_periods_dedup_advisor(self):
        p = os.path.join(self.d, "p", "sub", "s.jsonl")
        with open(p, "w") as f:
            f.write(line("a", "2026-11-25T08:00:00Z", "claude-sonnet-5-5", output_tokens=10**6) + "\n")
            f.write(line("a", "2026-11-25T08:00:00Z", "claude-sonnet-5-5", output_tokens=10**6) + "\n")
            f.write(line("b", "2026-11-25T06:00:00Z", "claude-sonnet-5-5", output_tokens=10**6) + "\n")
            f.write(line("c", "2026-11-25T09:00:00Z", "<synthetic>", output_tokens=10**6) + "\n")
            f.write(line("d", "2026-11-25T09:00:00Z", "claude-sonnet-5-5", iterations=[
                {"type": "message", "output_tokens": 10**6},
                {"type": "advisor_message", "model": "claude-opus-5-5", "input_tokens": 10**6}]) + "\n")
        r = api_budget._compute(now=api_budget._ts("2026-11-25T10:00:00Z"))
        self.assertEqual(r["requests"], 2)
        self.assertAlmostEqual(r["spent"], 24.0)  # 10 + (10 + 4)
        self.assertEqual((r["day"], r["days"]), (25, 30))
        r = api_budget._compute(now=api_budget._ts("2026-12-02T10:00:00Z"))  # new month
        self.assertEqual(r["spent"], 0)

    def test_no_conf(self):
        os.remove(self.conf)
        self.assertIn("error", api_budget._compute())


if __name__ == "__main__":
    unittest.main()
