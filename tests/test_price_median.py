import json
import runpy
import subprocess
import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CALCULATOR = ROOT / "scripts" / "price_median.py"
COMMAND = [sys.executable, "-I", "-B", "-S", str(CALCULATOR)]
summarize = runpy.run_path(str(CALCULATOR))["summarize"]


def calculate(*args):
    return json.loads(subprocess.check_output([*COMMAND, *map(str, args)], text=True, encoding="utf-8"))


class PriceMedianTests(unittest.TestCase):
    def test_boundary_cases(self):
        fixtures = json.loads((ROOT / "tests/boundary-cases.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(fixtures["version"], (ROOT / "VERSION").read_text(encoding="utf-8").strip())
        cases = fixtures["cases"]
        self.assertEqual(len({case["id"] for case in cases}), len(cases))
        for case in cases:
            if "calculator" not in case:
                continue
            with self.subTest(case=case["id"]):
                result = calculate(*case["calculator"])
                for key, value in case["expected"].items():
                    self.assertEqual(result[key], value, key)

    def assert_no_market_verdict(self, report):
        for key in ("tier", "median", "difference", "difference_percent", "trusted_floor_index",
                    "trusted_floor_price", "floor_difference", "floor_difference_percent",
                    "negotiation_target_price", "negotiation_target_95pct"):
            self.assertIsNone(report[key], key)
        self.assertEqual(report["middle_prices"], [])
        self.assertFalse(report["highlight_red"])
        self.assertFalse(report["narrow_tax_band"])

    def test_small_pools_only_compare_individuals(self):
        pairs = [
            {"peer_price": "80", "difference": "10", "difference_percent": "12.5"},
            {"peer_price": "100", "difference": "-10", "difference_percent": "-10"},
        ]
        for size in range(3):
            with self.subTest(size=size):
                report = calculate("--basis-unverified", 90, *(80, 100)[:size])
                self.assert_no_market_verdict(report)
                self.assertEqual(report["verdict"], "insufficient_samples")
                self.assertEqual(report["conclusion"],
                                 f"样本不足（仅核实 {size} 家可比同行）" if size else "暂无公开标价可比")
                self.assertEqual(report["peer_comparisons"], pairs[:size])
                self.assertEqual([report[k] for k in ("cheaper_count", "equal_count", "dearer_count")],
                                 [min(size, 1), 0, max(size - 1, 0)])

    def test_missing_factory_only_records_prices(self):
        for prices in ([], [80], [90, 100], [110, 80, 100], [110, 1, 80, 100, 90]):
            with self.subTest(prices=prices):
                report = summarize(None, map(Decimal, prices), basis_unverified=True)
                self.assertEqual(report, calculate("--no-factory-price", *prices, "--basis-unverified"))
                self.assertEqual(report["factory_price_mode"], "missing")
                self.assertFalse(report["factory_tax_rate_sensitive"])
                self.assertFalse(report["narrow_tax_band"])
                self.assertFalse(report["highlight_red"])
                self.assertEqual(report["peer_comparisons"], [])
                for key in ("raw_factory_price", "effective_factory_price", "tier",
                            "cheaper_count", "equal_count", "dearer_count", "difference",
                            "difference_percent", "floor_difference", "floor_difference_percent"):
                    self.assertIsNone(report[key])
                if len(prices) < 3:
                    self.assert_no_market_verdict(report)
                else:
                    odd = len(prices) == 3
                    self.assertEqual(report["median"], "100" if odd else "95")
                    self.assertEqual(report["middle_prices"], ["100"] if odd else ["90", "100"])
                    self.assertEqual(report["trusted_floor_price"], "80")
                    self.assertEqual(report["trusted_floor_index"], 1)
                    self.assertEqual(report["negotiation_target_price"], "80")
                    self.assertEqual(report["negotiation_target_95pct"], "95.00" if odd else "90.25")
                if prices:
                    self.assertIsNone(report["verdict"])
                    self.assertEqual(report["conclusion"], "缺我方未税价，暂不判定")
                else:
                    self.assertEqual(report["verdict"], "insufficient_samples")
                    self.assertEqual(report["conclusion"], "暂无公开标价可比")
                self.assertEqual(report["sorted_peer_prices"], [str(p) for p in sorted(prices) if p != 1])
                self.assertEqual(report["suspected_bait_prices"], ["1"] if 1 in prices else [])

    def test_inclusive_price_uses_unrounded_estimate_for_all_comparisons(self):
        peers = ["24", "26.58", "26.59", "44.25"]
        report = summarize(Decimal("50"), map(Decimal, peers), factory_tax_inclusive=True)
        self.assertEqual(report, calculate("50", *peers, "--factory-tax-inclusive"))
        self.assertEqual(report["factory_price_mode"], "cn_tax_inclusive_estimated_13pct")
        self.assertEqual(report["raw_factory_price"], "50")
        self.assertFalse(report["factory_tax_rate_sensitive"])
        self.assertEqual(report["median"], "26.585")
        self.assertEqual(report["tier"], 3)
        self.assertEqual(report["verdict"], "no_price_advantage")
        self.assertTrue(report["highlight_red"])
        self.assertEqual(report["conclusion"], "无价格优势（明显偏贵）")
        self.assertEqual([report[k] for k in ("cheaper_count", "equal_count", "dearer_count")], [3, 0, 1])
        estimated = Decimal(50) / Decimal("1.13")
        self.assertAlmostEqual(Decimal(report["effective_factory_price"]), estimated, places=25)
        for prefix, price in (("", Decimal("26.585")), ("floor_", Decimal(24))):
            self.assertAlmostEqual(Decimal(report[prefix + "difference"]), estimated - price, places=25)
            self.assertAlmostEqual(Decimal(report[prefix + "difference_percent"]),
                                   (estimated - price) * 100 / price, places=24)

    def test_inclusive_endpoints_and_peer_basis_are_independent(self):
        for raw, peers, tier, sensitive, narrow in (
            ("90", [90, 110, 120], 1, False, False),  # upper end equals floor
            ("100", [90, 110, 120], 1, True, True),
            ("101.70", [90, 110, 120], 1, True, True),  # estimate equals floor
            ("100", [100, 100, 110], 1, False, False),  # tied lines, floor wins
            ("100", [80, 110, 120], 2, False, False),
            ("100", [80, 100, 120], 2, True, False),  # upper end equals median
            ("106", [80, 100, 120], 2, True, True),
            ("113", [80, 100, 120], 3, False, False),  # estimate equals median
            ("113", [100, 105, 120], 1, True, True),  # crosses both lines
        ):
            with self.subTest(raw=raw, peers=peers):
                report = summarize(Decimal(raw), map(Decimal, peers), factory_tax_inclusive=True,
                                   basis_unverified=True)
                self.assertEqual(report["tier"], tier)
                self.assertEqual(report["factory_tax_rate_sensitive"], sensitive)
                self.assertEqual(report["narrow_tax_band"], narrow)
                self.assertEqual("请确认税率" in report["conclusion"], sensitive)
                self.assertEqual("税运窄缝" in report["conclusion"], narrow)
                if tier == 3:
                    self.assertFalse(report["highlight_red"])
                    self.assertEqual(report["equal_count"], 1)

    def test_inclusive_small_pools_have_no_tax_verdict(self):
        for count in range(3):
            peers = [80, 100][:count]
            report = calculate("--factory-tax-inclusive", 113, *peers)
            self.assert_no_market_verdict(report)
            self.assertFalse(report["factory_tax_rate_sensitive"])
            self.assertEqual(Decimal(report["effective_factory_price"]), 100)
            plain = calculate(100, *peers)
            self.assertEqual(plain["factory_price_mode"], "untaxed")
            self.assertEqual(plain["raw_factory_price"], plain["effective_factory_price"])
            self.assertFalse(plain["factory_tax_rate_sensitive"])
            for key in ("cheaper_count", "equal_count", "dearer_count", "peer_comparisons"):
                self.assertEqual(report[key], plain[key])

    def test_cli_requires_factory_or_explicit_market_mode(self):
        for args in ([], ["--factory-tax-inclusive"],
                     ["--no-factory-price", "--factory-tax-inclusive", "50"]):
            with self.subTest(args=args):
                run = subprocess.run([*COMMAND, *args], capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(run.returncode, 2)
                self.assertEqual(run.stdout, "")

    def test_isolation_thresholds_use_original_median_and_one_prefix(self):
        cases = [
            ([1, 90, 100, 110], 0),  # Too few suppliers.
            ([50, 90, 100, 110, 120], 0),  # Exactly half the raw median.
            (["49.99999999999999999999999999999", 90, 100, 110, 120], 1),
            ([40, "71.99999999999999999999999999999", 100, 110, 120], 0),
            ([40, 72, 100, 110, 120], 1),  # Exactly 1.8 times.
            ([49, 89, 90, 110, 115, 120], 1),  # Raw median is 100.
            ([1, 1, 90, 100, 110, 120, 130], 0),  # Only one allowed, no gap.
            ([1, 10, 90, 100, 110, 120, 130], 1),  # Do not filter again.
            ([2, 5, 20, 90, 100, 105, 110, 120], 2),  # Both gaps qualify.
            ([2, 5, 7, 90, 100, 105, 110, 120], 1),  # Fall back to one.
            ([2, 2, 7, 90, 100, 105, 110, 120], 2),  # Equal independent prices.
            ([1, 1, 1, 80, 85, 90, 95, 100, 105, 110, 115, 120], 0),  # Cap at two.
        ]
        for prices, excluded in cases:
            with self.subTest(prices=prices):
                report = summarize(Decimal("90"), map(Decimal, reversed(prices)))
                self.assertEqual(report["input_peer_count"], len(prices))
                self.assertEqual(report["suspected_bait_count"], excluded)
                self.assertEqual(report["suspected_bait_prices"], list(map(str, prices[:excluded])))
                self.assertEqual(report["comparable_suppliers"], len(prices) - excluded)
                self.assertEqual(report["sorted_peer_prices"], list(map(str, prices[excluded:])))
                self.assertEqual(report["min_peer_price"], str(prices[excluded]))
                self.assertEqual(report["max_peer_price"], str(prices[-1]))

    def test_keep_outliers_changes_all_clean_pool_statistics(self):
        peers = [120, 1, 80, 90, 100, 10, 110, 115]
        clean = calculate(90, *peers, "--basis-unverified")
        kept = calculate("--keep-outliers", 90, "--basis-unverified", *peers)
        fields = ("suspected_bait_prices", "comparable_suppliers", "min_peer_price", "cheaper_count",
                  "equal_count", "dearer_count", "trusted_floor_price", "middle_prices", "median", "tier")
        self.assertEqual([clean[k] for k in fields], [["1", "10"], 6, "80", 1, 1, 4, "90", ["100", "110"], "105", 1])
        self.assertEqual([kept[k] for k in fields], [[], 8, "1", 3, 1, 4, "10", ["90", "100"], "95", 2])
        self.assertTrue(clean["narrow_tax_band"])
        self.assertTrue(kept["narrow_tax_band"])

    def test_floor_position_is_one_based_and_uses_clean_count(self):
        for count, index in ((3, 1), (4, 1), (5, 2), (8, 2), (9, 3), (12, 3), (13, 4),
                             (17, 5), (20, 5), (29, 8), (32, 8), (100, 25)):
            with self.subTest(count=count):
                prices = list(range(100, 100 + count))
                if count >= 4:
                    prices.append(1)
                report = summarize(Decimal(100), map(Decimal, prices))
                self.assertEqual(report["comparable_suppliers"], count)
                self.assertEqual(report["trusted_floor_index"], index)
                self.assertEqual(report["trusted_floor_price"], str(99 + index))
                self.assertEqual(report["negotiation_target_price"], str(99 + index))

    def test_even_median_and_discount_keep_fractional_cents(self):
        report = calculate("0.12", "0.15", "0.10", "0.09", "0.11")
        self.assertEqual(report["middle_prices"], ["0.10", "0.11"])
        self.assertEqual(Decimal(report["median"]), Decimal("0.105"))
        self.assertEqual(Decimal(report["difference"]), Decimal("0.015"))
        self.assertEqual(Decimal(report["negotiation_target_95pct"]), Decimal("0.09975"))
        self.assertTrue(report["highlight_red"])

    def test_differences_use_each_reference_as_denominator(self):
        report = calculate(90, 70, 80, 100, 110, 120)
        self.assertEqual(report["difference"], "-10")
        self.assertEqual(report["difference_percent"], "-10")
        self.assertEqual(report["floor_difference"], "10")
        self.assertEqual(report["floor_difference_percent"], "12.5")
        self.assertEqual(report["negotiation_target_price"], "80")
        self.assertEqual(report["negotiation_target_95pct"], "95.00")

    def test_ties_and_boundaries_use_full_precision(self):
        tied = calculate(100, 100, 100, 100)
        self.assertEqual(tied["tier"], 1)
        self.assertEqual(tied["equal_count"], 3)
        self.assertEqual(tied["conclusion"], "王牌底价优势")
        for factory, tier, red in [
            ("80", 1, False),
            ("80.0000000000000000000000000001", 2, False),
            ("99.9999999999999999999999999999", 2, False),
            ("100", 3, False),
            ("101.9999999999999999999999999999", 3, False),
            ("102", 3, True),
        ]:
            with self.subTest(factory=factory):
                report = summarize(Decimal(factory), map(Decimal, [80, 100, 120]))
                self.assertEqual(report["tier"], tier)
                self.assertEqual(report["highlight_red"], red)
                if tier == 3:
                    self.assertEqual(report["verdict"], "no_price_advantage")
                    self.assertEqual(report["conclusion"],
                                     "无价格优势（明显偏贵）" if red else "无价格优势（略贵或持平）")

    def test_tax_flag_requires_strict_crossing_without_reclassification(self):
        for tier, peers, verdict, regular, warned in (
            (1, [113, 130, 140], "top_floor_advantage", "王牌底价优势",
             "王牌底价优势（处于税运窄缝，建议顺手核 1–2 家未税口径）"),
            (2, [90, 113, 140], "mid_lower_negotiable", "中等偏优（可聊可压价）",
             "中等偏优（接近中间价税运窄缝，需核 1–2 家未税口径）"),
        ):
            for factory, crossing in (("99", False), ("100", False),
                                      ("100.0000000000000000000000000001", True)):
                with self.subTest(tier=tier, factory=factory):
                    normal = summarize(Decimal(factory), map(Decimal, peers))
                    flagged = summarize(Decimal(factory), map(Decimal, peers), basis_unverified=True)
                    self.assertEqual(normal["tier"], tier)
                    self.assertEqual(normal["verdict"], verdict)
                    self.assertEqual(normal["conclusion"], regular)
                    self.assertFalse(normal["narrow_tax_band"])
                    expected = dict(normal, narrow_tax_band=True, conclusion=warned) if crossing else normal
                    self.assertEqual(flagged, expected)
        self.assertEqual(calculate(100, 90, 100, 120), calculate(100, 90, 100, 120, "--basis-unverified"))

    def test_cross_platform_median_reversal(self):
        a = calculate(95, 80, 81, 100, 110, 120)
        b = calculate(95, 82, 83, 100, 110, 120)
        pooled = calculate(95, 80, 81, 82, 83, 100, 110, 120)
        for platform in (a, b):
            self.assertEqual(platform["verdict"], "mid_lower_negotiable")
        self.assertEqual(pooled["middle_prices"], ["83"])
        self.assertEqual(pooled["verdict"], "no_price_advantage")

    def test_invalid_prices_are_rejected(self):
        for invalid in ("0", "-1", "NaN", "Infinity", "quoted"):
            for prices in (("100", invalid), (invalid, "100")):
                with self.subTest(prices=prices):
                    process = subprocess.run(
                        [*COMMAND, *prices, "110", "120"],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                    )
                    self.assertEqual(process.returncode, 2)
                    self.assertEqual(process.stdout, "")


if __name__ == "__main__":
    unittest.main()
