"""Run with python3 verify.py. All model responses are local test doubles."""
import io, json, os, unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from evidence import RECORDS, select_records, ENTRY
from server import Handler, phase_context

def request(reason="希望核对收入", phase="entry", answer=None, failure=None, key="test-only"):
    payload = json.dumps(dict(reason=reason, phase=phase)).encode()
    handler = SimpleNamespace(path="/api/review", headers={"Content-Length":len(payload)},
        rfile=io.BytesIO(payload), respond=lambda status, data: (status, data))
    out = []
    handler.respond = lambda status, data: out.append((status,data))
    def model(req, timeout):
        inputs = json.loads(json.loads(req.data)["messages"][1]["content"])
        assert ("E03" in inputs["证据"]) == (phase == "outcome")
        if failure: raise failure
        message = answer or {"interpretation":"交付金额尚未披露[E01]。", "question":"下次用什么指标验证？"}
        return io.BytesIO(json.dumps({"choices":[{"message":{"content":json.dumps(message)}}]}).encode())
    with patch.dict(os.environ, AI_API_KEY=key), patch("server.urlopen", side_effect=model):
        Handler.do_POST(handler)
    return out[0]

class Review(unittest.TestCase):
    def setUp(self):
        # Build tests must never fetch live prices, even with production keys set.
        market = patch("server.market_context", return_value=([], "离线测试"))
        self.market = market.start()
        self.addCleanup(market.stop)

    def test_phases(self):
        for phase in ("entry","outcome"):
            status, data = request(phase=phase)
            self.assertEqual(status,200); self.assertEqual(data["sources"][0]["id"],"E01")
    def test_cutoff(self):
        self.assertEqual(set(phase_context("entry")[1]),{"E01","N01","E02"})
    def test_cutoff_with_market(self):
        bars = [dict(RECORDS[0], id="M202503" + day,
                     available_at=f"2025-03-{day}T15:00:00+08:00")
                for day in ("07", "10")]
        self.market.return_value = bars, "测试行情"
        self.assertEqual(set(phase_context("entry")[1]),
                         {"E01", "N01", "E02", "M20250307"})
        outcome = phase_context("outcome")[1]
        self.assertIn("M20250307", outcome)
        self.assertIn("M20250310", outcome)

    def test_quality(self):
        for change in ({"available_at":""},{"status":"过期"},{"raw":""}):
            valid, errors=select_records([dict(RECORDS[0],**change)],ENTRY)
            self.assertFalse(valid); self.assertTrue(errors)
        self.assertTrue(select_records([RECORDS[0],dict(RECORDS[0],raw="冲突")],ENTRY)[1])
    def test_block_input(self):
        self.assertEqual(request("帮我看看现在能不能买")[0],422)
    def test_block_output(self):
        self.assertEqual(request(answer={"interpretation":"建议买入[E01]","question":"为什么？"})[0],422)
    def test_no_evidence(self):
        for text in ("有待核实","见[E03]"):
            self.assertEqual(request(answer={"interpretation":text,"question":"依据？"})[0],422)
    def test_missing(self):
        self.assertEqual(request(reason="")[0],400);self.assertEqual(request(key="")[0],503)
    def test_failure(self):
        self.assertEqual(request(failure=TimeoutError())[0],502)
        self.assertEqual(request(failure=HTTPError("",429,"",{},None))[0],502)

class PersonalDecision(unittest.TestCase):
    def setUp(self):
        self.form = dict(symbol="000001.SZ", entry="2025-03-10T10:00", exit="2025-03-24T10:00",
                         quantity="100", buy="11", sell="11.55", note="希望核对当时的说法", simulate_failure=True)

    def test_failure_demo_and_pnl(self):
        from decisions import build_case
        case = build_case(self.form)
        self.assertIn("获取失败", case["market_status"])
        self.assertEqual(case["pnl"], "55.00")
        self.assertEqual(case["pct"], "5.00%")
        self.assertEqual([r["id"] for r in case["records"]], ["E02", "E04"])

    def test_invalid_trade(self):
        from decisions import build_case
        for change in ({"symbol":"foo"}, {"sell":"0"}, {"quantity":"1.5"}, {"exit":self.form["entry"]}):
            with self.assertRaises(ValueError):
                build_case(dict(self.form, **change))

    def test_real_response_format(self):
        from decisions import build_case, stock_bars, millis
        bar=dict(date_ms=millis("2025-03-10"),open_price=11,low_price=10,high_price=12,close_price=11)
        wire={"code":0,"data":{"item":[bar]}}
        stock_bars.cache_clear()
        self.addCleanup(stock_bars.cache_clear)
        with patch.dict(os.environ, FUYAO_API_KEY="test"), patch("decisions.urlopen",return_value=io.BytesIO(json.dumps(wire).encode())):
            case=build_case(dict(self.form,simulate_failure=False))
        entry,_=select_records(case["records"],case["entry"])
        outcome,_=select_records(case["records"],case["exit"])
        self.assertNotIn("M20250310",entry)
        self.assertIn("open_price=11",outcome["M20250310"]["raw"])

if __name__=="__main__": unittest.main(verbosity=2)
