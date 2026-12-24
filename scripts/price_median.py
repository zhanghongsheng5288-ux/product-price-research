#!/usr/bin/env python3
"""Compare one factory quote with one normalized price per independent supplier."""

import argparse
import json
import sys
from bisect import bisect_left, bisect_right
from decimal import Decimal, InvalidOperation, localcontext

CN_TAX_ESTIMATE = "cn_tax_inclusive_estimated_13pct"
TAX_FACTOR = Decimal("1.13")


def positive_price(text):
    try:
        amount = Decimal(text)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError("use a positive decimal price") from error
    if not amount.is_finite() or amount <= 0:
        raise argparse.ArgumentTypeError("use a finite price greater than zero")
    return amount


def _median(ordered):
    count = len(ordered)
    return (ordered[(count - 1) // 2] + ordered[count // 2]) / 2


def _bait_count(ordered):
    """Choose at most one prefix, using the original median for every check."""
    count = len(ordered)
    if count < 5:
        return 0
    cutoff = Decimal("0.5") * _median(ordered)
    for k in range(min(2, count // 4), 0, -1):
        last = ordered[k - 1]
        if last < cutoff and ordered[k] >= Decimal("1.8") * last:
            return k
    return 0


def _tier(price, floor, median):
    # The floor wins ties, including when both market lines coincide.
    if price <= floor:
        return 1
    return 2 if price < median else 3


def summarize(factory, peers, basis_unverified=False, keep_outliers=False, factory_tax_inclusive=False):
    """Accept Decimal prices. The market lines depend only on clean peer prices."""
    prices = sorted(peers)
    terms = prices if factory is None else (factory, *prices)
    raw = factory
    estimated = factory is not None and factory_tax_inclusive
    with localcontext() as context:
        if terms:
            integer_digits = max(1, *(value.adjusted() + 1 for value in terms))
            fraction_digits = max(0, *(-value.as_tuple().exponent for value in terms))
            context.prec = integer_digits + fraction_digits + 32
        if estimated:
            context.prec = max(60, context.prec)
            factory = raw / TAX_FACTOR

        excluded = 0 if keep_outliers else _bait_count(prices)
        ordered = prices[excluded:]
        count = len(ordered)
        result = {
            "factory_price_mode": CN_TAX_ESTIMATE if estimated else "missing" if factory is None else "untaxed",
            "raw_factory_price": str(raw) if raw is not None else None,
            "effective_factory_price": str(factory) if factory is not None else None,
            "factory_tax_rate_sensitive": False,
            "input_peer_count": len(prices),
            "suspected_bait_count": excluded,
            "suspected_bait_prices": [str(price) for price in prices[:excluded]],
            "comparable_suppliers": count,
            "sorted_peer_prices": [str(price) for price in ordered],
            "min_peer_price": str(ordered[0]) if count else None,
            "max_peer_price": str(ordered[-1]) if count else None,
            "cheaper_count": None,
            "equal_count": None,
            "dearer_count": None,
            "tier": None,
            "verdict": "insufficient_samples",
            "conclusion": "暂无公开标价可比",
            "trusted_floor_index": None,
            "trusted_floor_price": None,
            "median": None,
            "middle_prices": [],
            "difference": None,
            "difference_percent": None,
            "floor_difference": None,
            "floor_difference_percent": None,
            "negotiation_target_price": None,
            "negotiation_target_95pct": None,
            "narrow_tax_band": False,
            "highlight_red": False,
            "peer_comparisons": [],
        }
        if count >= 3:
            floor_index = (count - 1) // 4
            floor = ordered[floor_index]
            median = _median(ordered)
            middle = ordered[(count - 1) // 2:count // 2 + 1]
            result.update(
                trusted_floor_index=floor_index + 1,
                trusted_floor_price=str(floor),
                median=str(median),
                middle_prices=[str(price) for price in middle],
                negotiation_target_price=str(floor),
                negotiation_target_95pct=str(median * Decimal("0.95")),
            )

        if factory is None:
            if count:
                result.update(verdict=None, conclusion="缺我方未税价，暂不判定")
            return result

        start, end = bisect_left(ordered, factory), bisect_right(ordered, factory)
        result.update(cheaper_count=start, equal_count=end - start, dearer_count=count - end)
        if not count:
            return result

        if count < 3:
            result["conclusion"] = f"样本不足（仅核实 {count} 家可比同行）"
            for price in ordered:
                difference = factory - price
                result["peer_comparisons"].append({
                    "peer_price": str(price),
                    "difference": str(difference),
                    "difference_percent": str(difference * 100 / price),
                })
            return result

        difference = factory - median
        floor_difference = factory - floor
        tier = _tier(factory, floor, median)
        sensitive = estimated and _tier(raw, floor, median) != tier
        result.update(
            tier=tier,
            factory_tax_rate_sensitive=sensitive,
            difference=str(difference),
            difference_percent=str(difference * 100 / median),
            floor_difference=str(floor_difference),
            floor_difference_percent=str(floor_difference * 100 / floor),
        )

        if tier in (1, 2):
            # Use the exact upper endpoint instead of reversing a recurring division.
            upper = raw if estimated else factory * TAX_FACTOR
            narrow = basis_unverified and upper > (floor if tier == 1 else median)
            if tier == 1:
                verdict, label = "top_floor_advantage", "王牌底价优势"
                hint = "处于税运窄缝，建议顺手核 1–2 家未税口径" if narrow else ""
            else:
                verdict, label = "mid_lower_negotiable", "中等偏优"
                hint = "接近中间价税运窄缝，需核 1–2 家未税口径" if narrow else "可聊可压价"
            if sensitive:
                hint = "按13%扣税暂估，原厂实际税点会影响档位，请确认税率"
                if narrow:
                    hint += "，另核同行税运窄缝"
            result.update(verdict=verdict, narrow_tax_band=narrow,
                          conclusion=f"{label}（{hint}）" if hint else label)
        else:
            red = difference * 100 >= 2 * median
            result.update(verdict="no_price_advantage", highlight_red=red,
                          conclusion="无价格优势（明显偏贵）" if red else "无价格优势（略贵或持平）")
    return result


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")

    parser = argparse.ArgumentParser(
        description="先传厂家未税价，再传同一采购档每家独立同行的折算单价。"
    )
    parser.add_argument("prices", type=positive_price, nargs="*", help="厂家价及同行价，摸底时只传同行价")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--factory-tax-inclusive", action="store_true",
                      help="国内原厂含税价未写税点，按 13%% 暂估未税价并检查是否跨档。")
    mode.add_argument("--no-factory-price", action="store_true",
                      help="用户已确认只摸底市场，所有位置参数都是同行价。")
    parser.add_argument(
        "--basis-unverified", action="store_true",
        help="关键同行口径待核，检查前两档的税运窄缝并提示核价。",
    )
    parser.add_argument(
        "--keep-outliers", action="store_true",
        help="保留全部同行价，关闭疑似引流价自动隔离。",
    )
    args = parser.parse_intermixed_args()
    if not args.no_factory_price and not args.prices:
        parser.error("请提供厂家价，或用 --no-factory-price 只看市场价")
    factory = None if args.no_factory_price else args.prices.pop(0)
    report = summarize(factory, args.prices, args.basis_unverified, args.keep_outliers,
                       factory_tax_inclusive=args.factory_tax_inclusive)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
