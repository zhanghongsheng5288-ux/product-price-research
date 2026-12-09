# Synthetic Example

以下公司、商品和价格全部为虚构，仅用于演示工作流。

## Factory input

- Product: powder-coated steel storage rack
- Factory price: CNY 180/set, tax-exclusive
- Quantity: 50 sets
- Size: 1800 × 900 × 400 mm
- Upright thickness: 1.2 mm
- Shelf thickness: 0.6 mm
- Configuration: 5 shelves, complete set

## Public-page observations

### Fictional Supplier A

- Complete 5-shelf set
- Same dimensions and thicknesses
- 50-set price: CNY 220/set
- Current price basis explicitly matches a tax-exclusive factory product price
- Result: strong comparable

### Fictional Supplier B

- Title says “5-tier rack”
- Price is for one replacement shelf
- Result: price lead, excluded

### Fictional Supplier C

- Complete set and same dimensions
- Upright thickness not stated
- Missing thickness could change the result
- Result: partial comparable; use only to identify the missing field

### Fictional Suppliers D and E

- Complete set, aligned specifications and 50-set prices: CNY 210 and CNY 230
- Both prices have the same verified tax-exclusive factory price basis as supplier A.
- Result: strong comparables

## Calculation

Formal prices: 210, 220, 230  
Median: 220  
Difference rate: `(180 - 220) / 220 = -18.18%`

## Output

If only Supplier A were verified, report that the factory is CNY 40 per set (18.18%) below A at 50 sets. Report one direct comparable and give the supporting page.

Under matching public specifications and quantity, the factory has a clear price advantage. Physical quality still requires later sample or inspection confirmation.

In a live task, the user would receive original product-page screenshots for A, D and E.

## 无法直接比价时的询价名单

如果三个平台里只有相近的货架报价，保留公开原价、实际起订量和板厚差异。假设一家店有营业执照，公开报告未核到货架产线，在名单中写「身份未核实」，并给助理留一句话：“按我们的立柱和层板厚度，50 套不含税多少钱？这款在哪家工厂生产？”

## 同一套货架的两种复核

- **厂家报 ¥225/套。** 同一批 50 套、三个同行参考价仍为 ¥210、¥220、¥230。中位价为 ¥220，厂家高 ¥5/套（2.27%）。给厂家一张纯文字图，写清规格、数量、同行公司和价格，并标红“无价格优势”。真实任务中填入实际查询日期。
- **同行 E 的页面只剩 10 套档。** 厂家仍报 50 套价。直接报告与 A、D 的价差：180 元分别低 40 元和 30 元。报告已核实的 50 套同行两家，E 的 10 套档单列。
