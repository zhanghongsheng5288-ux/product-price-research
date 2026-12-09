# Comparable Evidence and Anomaly Rules

Read this reference when a listing has multiple variants, a price range, inconsistent units, an unusually low price, or conflicting page fields.

## Internal evidence levels

- **Strong comparable:** product identity, main price drivers, public quality tier, selected variant, quantity, sales scope and actual current product price align.
- **Partial comparable:** the main product is similar but a missing field could change the result. Use it only to discover what must be clarified.
- **Price lead:** search result price, unbound range, inaccessible page, conflicting page or unrelated variant. Do not use it in the median.

One strong comparable supports a supplier-specific price difference. A market median uses at least 3 different strong-comparable peers. Exclude the factory under review. Multiple listings by one legal supplier count once within a platform and once in a combined sample. Use company identity, website/domain, address and platform company profile when names differ. For conflicting prices from the same supplier, use the better-supported price for the exact configuration, tier and basis. If conflicting prices for the same order are equally supported and cannot be reconciled, keep both as evidence, seek the applicable quote and omit that supplier from the combined median. Keep platform-specific offers separate only when the source confirms they are available on their stated terms.

## Variant and set binding

Before comparing a set, combination product or multi-variant listing, answer: “What exactly does this price buy?”

- A title containing “set” does not prove that the listed price covers the complete set.
- Select the target configuration and bind the price to its SKU and quantity tier. Different SKUs may legitimately have the same price if each is independently bound to the quote.
- If `piece`, `set` or `unit` conflicts with the configuration, downgrade or exclude the sample.
- If switching between single, double and complete-set options does not produce a traceable price, exclude it.
- If a supplier's listing publishes fixed prices for every component in the same series, a complete set may be calculated by addition. Check that all component specifications align with the factory set and that the component quantities at the requested number of sets meet their respective MOQ and price tiers. Show every component price and the formula.

## Price-basis evidence

- Supplier-supported trade terms do not establish the current listing's trade term.
- Unknown tax, freight, trade term or scope stays unknown. A documented split on the actual quote can establish the product-only price. Keep the raw amount, adjustment and result together.
- A price with an unreconciled basis cannot enter the same median as aligned prices.
- A separate sensitivity observation is allowed when evidence supplies both numeric bounds and the binary result is unchanged throughout the interval. Unreconciled prices still do not count as formal comparable suppliers.
- Promotions may be used only when their validity, buyer eligibility, applicable quantity, product scope and actual price are verified. Record an expired or undated promotional amount separately from the current regular price.
- Ordinary packaging differences matter only when their supported cost could change the binary result.

## Exclude or separate

- accessories, samples, deposits, used, refurbished or defective goods;
- price and quantity tier do not match;
- variant switch does not bind to a price;
- title, attributes, images and price conflict;
- exact price is available only by inquiry;
- different public quality tier or product scope;
- current page cannot be inspected sufficiently.

Investigate an unusually low price before using it. Do not accept or reject it merely because it is low.

## Calculation

Sort formal comparable prices ascending. Check that the number of prices equals the number of independent peers. When Python 3 is available, run `python3 scripts/price_median.py 95 80 81 82 83 100 110 120` from the skill folder to show the sorted prices, selected middle value, difference and verdict. Pass the already aligned factory price first and one verified price per independent peer. Repeat for each qualified platform and the pooled set. The script performs arithmetic after evidence review. Use a calculator or show the middle row by hand when Python is unavailable.

- Odd sample count: use the middle value.
- Even sample count: average the two middle values.
- Use unrounded values for the decision. Show enough decimal places that the displayed rate communicates the same side of each cutoff as the underlying calculation.

Difference rate: `(tax-exclusive factory price - same-quantity comparable median) / comparable median`

- `<= -15%`: clear advantage;
- `> -15%` and `<= -5%`: advantage;
- `> -5%`: no advantage.

Check both the platform medians and the deduplicated combined median. If the platform results disagree or combining them reverses the shared verdict, follow step 6 of the main workflow and retain the individual observations.

The conclusion concerns public specifications and public price evidence only. It does not prove physical quality or profit.
