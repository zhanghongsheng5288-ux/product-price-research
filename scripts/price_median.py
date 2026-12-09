#!/usr/bin/env python3
"""Calculate a benchmark from already verified, independent peer prices."""

import argparse
from decimal import Decimal, InvalidOperation, localcontext
import json


def positive_price(text):
    try:
        amount = Decimal(text)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError("use a positive decimal price") from error
    if not amount.is_finite() or amount <= 0:
        raise argparse.ArgumentTypeError("use a finite price greater than zero")
    return amount


def summarize(factory, peers):
    ordered = sorted(peers)
    count = len(ordered)
    result = {
        "comparable_suppliers": count,
        "sorted_peer_prices": [str(price) for price in ordered],
        "verdict": "insufficient_evidence",
        "conclusion": "证据不足",
        "median": None,
        "highlight_red": False,
    }
    if count < 3:
        return result

    terms = (factory, *ordered)
    with localcontext() as context:
        integer_digits = max(1, *(value.adjusted() + 1 for value in terms))
        fraction_digits = max(0, *(-value.as_tuple().exponent for value in terms))
        context.prec = integer_digits + fraction_digits + 32

        left, right = ordered[(count - 1) // 2], ordered[count // 2]
        median = (left + right) / 2
        difference = factory - median
        percentage_numerator = difference * 100

        if percentage_numerator <= -15 * median:
            verdict = "clear_price_advantage"
        elif percentage_numerator <= -5 * median:
            verdict = "price_advantage"
        else:
            verdict = "no_price_advantage"

        middle = [left] if count % 2 else [left, right]
        result.update(
            verdict=verdict,
            conclusion="无价格优势" if verdict == "no_price_advantage" else "有价格优势",
            median=str(median),
            middle_prices=[str(price) for price in middle],
            difference=str(difference),
            difference_percent=str(percentage_numerator / median),
            highlight_red=percentage_numerator >= 2 * median,
        )
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Pass the factory price followed by one matched product price per independent peer."
    )
    parser.add_argument("factory", type=positive_price)
    parser.add_argument("peers", type=positive_price, nargs="*")
    args = parser.parse_args()
    print(json.dumps(summarize(args.factory, args.peers), ensure_ascii=False))


if __name__ == "__main__":
    main()
