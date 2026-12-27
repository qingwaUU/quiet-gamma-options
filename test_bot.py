#!/usr/bin/env python3
"""Stdlib unit tests for bot.py helpers and the main.py receipt copy."""
import datetime
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bot  # noqa: E402
import main as entrypoint  # noqa: E402


class TestTag(unittest.TestCase):
    def test_format(self):
        self.assertEqual(bot.make_tag("abc12345", 1), "mf1.abc12345.1")
        self.assertEqual(bot.make_tag("ABC12345", 17), "mf1.abc12345.17")

    def test_rejects_bad_commit(self):
        for bad in ("", "abc123", "abc123456", "zzzzzzzz", None):
            with self.assertRaises(ValueError):
                bot.make_tag(bad, 1)

    def test_rejects_bad_counter(self):
        for bad in (0, -1, "1", None):
            with self.assertRaises(ValueError):
                bot.make_tag("abc12345", bad)


class TestSpreadGate(unittest.TestCase):
    def test_live_quotes_from_brief(self):
        # Coordinator-checked 2026-12-27: BTC 30000C 20440/20620 (0.88%),
        # BTC 35000C 15600/15780 (1.15%), ETH 1200C 425/431 (1.40%).
        self.assertAlmostEqual(bot.spread_pct(20440, 20620), 0.88, places=2)
        self.assertAlmostEqual(bot.spread_pct(15600, 15780), 1.15, places=2)
        self.assertAlmostEqual(bot.spread_pct(425, 431), 1.40, places=2)
        self.assertTrue(bot.spread_ok(20440, 20620))

    def test_soft_and_hard_gates(self):
        self.assertFalse(bot.spread_ok(100, 106))   # 5.83% > 5% soft gate
        self.assertFalse(bot.spread_ok(100, 112))   # 11.3% > 10% hard gate
        self.assertTrue(bot.spread_ok(100, 104))    # 3.92% passes

    def test_unquotable(self):
        self.assertIsNone(bot.spread_pct(None, 10))
        self.assertIsNone(bot.spread_pct(10, None))
        self.assertIsNone(bot.spread_pct(0, 10))
        self.assertIsNone(bot.spread_pct(11, 10))   # crossed book
        self.assertFalse(bot.spread_ok(None, None))


class TestOccParse(unittest.TestCase):
    def test_call(self):
        parsed = bot.parse_occ("F270219C00008000")
        self.assertEqual(parsed["underlying"], "F")
        self.assertEqual(parsed["expiry"], datetime.date(2027, 2, 19))
        self.assertEqual(parsed["kind"], "call")
        self.assertEqual(parsed["strike"], 8.0)

    def test_put_fractional_strike(self):
        parsed = bot.parse_occ("SPY270115P00450500")
        self.assertEqual(parsed["kind"], "put")
        self.assertEqual(parsed["strike"], 450.5)

    def test_rejects_non_occ(self):
        for bad in ("BTC-29JAN27-30000-C", "", None, "F270219X00008000",
                    "F271319C00008000"):
            self.assertIsNone(bot.parse_occ(bad))


class TestUsPicking(unittest.TestCase):
    def _cand(self, symbol):
        parsed = bot.parse_occ(symbol)
        parsed["symbol"] = symbol
        return parsed

    def test_limit_price_cap(self):
        self.assertEqual(bot.us_limit_price(12.40, 8.0), 5.06)
        self.assertEqual(bot.us_limit_price(55.0, 36.0), 6.00)  # capped
        self.assertEqual(bot.us_limit_price(10.0, 10.0), 0.0)

    def test_pick_deep_itm(self):
        cands = [self._cand(s) for s in (
            "F270115C00008000",   # expiry before 2027-02-01: excluded
            "F270219C00012000",   # strike ~97% of spot: excluded
            "F270219C00008000",   # strike 65% of 12.40: the pick
            "F270219P00008000",   # put: excluded
        )]
        pick = bot.pick_us_candidate(cands, spot=12.40)
        self.assertEqual(pick["symbol"], "F270219C00008000")

    def test_pick_none_when_premium_busts_cap(self):
        # BAC-like: spot 55, strike 36 is 65% but intrinsic 19 >> $6 cap.
        cands = [self._cand("BAC270219C00036000")]
        self.assertIsNone(bot.pick_us_candidate(cands, spot=55.0))


class TestMainCopy(unittest.TestCase):
    def test_copy_byte_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "bot", "PREDICTED.json")
            dst = os.path.join(tmp, "output", "PREDICTED.json")
            os.makedirs(os.path.dirname(src))
            payload = b'{"agent": "quiet-gamma-options"}\n'
            with open(src, "wb") as f:
                f.write(payload)
            entrypoint.copy_receipt(src, dst)
            with open(dst, "rb") as f:
                self.assertEqual(f.read(), payload)
            # Idempotent: the sandbox runs main.py twice.
            entrypoint.copy_receipt(src, dst)
            with open(dst, "rb") as f:
                self.assertEqual(f.read(), payload)

    def test_missing_source_fails_loudly(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                entrypoint.copy_receipt(os.path.join(tmp, "nope.json"),
                                        os.path.join(tmp, "out.json"))

    def test_cli_exit_codes(self):
        here = os.path.dirname(os.path.abspath(__file__))
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "PREDICTED.json")
            dst = os.path.join(tmp, "sub", "PREDICTED.json")
            with open(src, "wb") as f:
                f.write(b"{}")
            ok = subprocess.run([sys.executable, os.path.join(here, "main.py"),
                                 src, dst], capture_output=True)
            self.assertEqual(ok.returncode, 0)
            bad = subprocess.run([sys.executable,
                                  os.path.join(here, "main.py"),
                                  os.path.join(tmp, "missing.json"), dst],
                                 capture_output=True)
            self.assertEqual(bad.returncode, 1)


if __name__ == "__main__":
    unittest.main()
