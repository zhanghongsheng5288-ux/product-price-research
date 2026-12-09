import json
import subprocess
import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CALCULATOR = ROOT / "scripts" / "price_median.py"


def calculate(factory, peers):
    args = [sys.executable, str(CALCULATOR), *map(str, [factory, *peers])]
    return json.loads(subprocess.check_output(args, text=True))


class PriceMedianTests(unittest.TestCase):
    def test_thresholds_and_medians(self):
        fixtures = [
            (100, [90, 100, 110], 100, "no_price_advantage", False),
            ("95.005", [90, 100, 110], 100, "no_price_advantage", False),
            (95, [90, 100, 110], 100, "price_advantage", False),
            (85, [90, 100, 110], 100, "clear_price_advantage", False),
            ("101.999", [90, 100, 110], 100, "no_price_advantage", False),
            (102, [90, 100, 110], 100, "no_price_advantage", True),
            (104, [140, 80, 120, 100], 110, "price_advantage", False),
            (176, [195, 220, 240], 220, "clear_price_advantage", False),
            (204, [180, 185, 200, 230, 240], 200, "no_price_advantage", True),
            (98, [110, 110, 120], 110, "price_advantage", False),
            (100, [104, 99, 108], 104, "no_price_advantage", False),
            (102, [95, 100, 105], 100, "no_price_advantage", True),
        ]
        for factory, peers, median, verdict, red in fixtures:
            with self.subTest(factory=factory, peers=peers):
                report = calculate(factory, peers)
                self.assertEqual(Decimal(report["median"]), median)
                self.assertEqual(report["verdict"], verdict)
                expected_conclusion = "无价格优势" if verdict == "no_price_advantage" else "有价格优势"
                self.assertEqual(report["conclusion"], expected_conclusion)
                self.assertEqual(report["highlight_red"], red)

    def test_three_sample_gate(self):
        for peers in ([], [120], [120, 130]):
            with self.subTest(peers=peers):
                report = calculate(100, peers)
                self.assertEqual(report["comparable_suppliers"], len(peers))
                self.assertEqual(report["verdict"], "insufficient_evidence")
                self.assertEqual(report["conclusion"], "证据不足")
                self.assertIsNone(report["median"])

    def test_cross_platform_median_reversal(self):
        a = calculate(95, [80, 81, 100, 110, 120])
        b = calculate(95, [82, 83, 100, 110, 120])
        pooled = calculate(95, [80, 81, 82, 83, 100, 110, 120])
        for platform in (a, b):
            self.assertEqual(platform["verdict"], "price_advantage")
        self.assertEqual(pooled["middle_prices"], ["83"])
        self.assertEqual(pooled["verdict"], "no_price_advantage")

    def test_invalid_prices_are_rejected(self):
        for invalid in ("0", "-1", "NaN", "Infinity", "quoted"):
            with self.subTest(price=invalid):
                process = subprocess.run(
                    [sys.executable, str(CALCULATOR), "100", invalid, "110", "120"],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(process.returncode, 2)
                self.assertEqual(process.stdout, "")


if __name__ == "__main__":
    unittest.main()
