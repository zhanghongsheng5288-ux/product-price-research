#!/usr/bin/env python3
"""从逐款、逐档的核价记录生成可筛选的四页采购比价工作簿。"""

import argparse
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
import json
import os
from pathlib import Path
import sys
from urllib.parse import parse_qsl, urlsplit

if __package__:
    from . import price_median
    from .workbook_xml import Cell, Sheet, external, jump, validate_url, write_xlsx
else:
    # Also support direct execution with python -I -S.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import price_median
    from workbook_xml import Cell, Sheet, external, jump, validate_url, write_xlsx

HOME, CONTACTS, DETAILS, ACCESS = "调研结论", "待询价名单", "平台价格明细", "访问与受阻记录"
PLATFORMS = ("1688", "阿里国际站", "中国制造网")
CATEGORIES = MAIN, ALT, BAIT, LEAD = ("同材质可比", "异材质低价替代", "疑似引流假价", "区间或门槛待核")
CHEAPER, SAME, HIGHER, OTHER, PENDING = "比我方便宜", "与我方持平", "比我方贵", "异材质替代", "待核实"
BAIT_CHECK = "疑似引流待核"
IDENTITIES = ("该款有自产证据", "关联工厂／工贸一体", "贸易／经销", "未核实")
PAGES = {"详情页已核": "详情页", "单品介绍页": "介绍页", "列表页线索": "列表页"}
CONTACT_HEADERS = (
    "公司编号", "建议怎么处理", "跟我的厂家比", "报价归类", "同行公司/店铺名", "所在平台",
    "这家最低折算单价", "比我方便宜/贵多少（-便宜/+贵）", "便宜/贵了百分之几", "网页原价和起订量",
    "点开看商品", "是工厂还是贸易商", "怎么看出来的（执照/验厂依据）", "点看资质证据",
    "对应明细号", "找他具体问哪句话", "问完记这里（自己填）",
)
DETAIL_HEADERS = (
    "明细号", "报价归类", "跟我的厂家比", "所在平台", "同行公司/店铺名", "网页商品名和规格",
    "网页写的原价", "售卖单位", "多少起卖（阶梯价）", "怎么换算成同单位的（含汇率）", "换算后单价",
    "比我方便宜/贵多少（-便宜/+贵）", "便宜/贵了百分之几", "材质厚薄/配件差在哪", "含税含运费吗",
    "价格从哪看到的", "对应公司编号", "点开看商品", "点开看店铺", "查价日期",
)
ACCESS_HEADERS = ("平台或网站", "什么页面", "打开核实了吗", "查到了什么 / 为什么没算进来", "点开看网页", "回到首页结论")
HEADER_ROW = 2


def required(obj, key):
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} 应为非空文本")
    return value.strip()


def records(obj, key):
    values = obj.get(key)
    if not isinstance(values, list) or not all(isinstance(v, dict) for v in values):
        raise ValueError(f"{key} 应为对象数组")
    return values


def positive(value, field):
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"{field} 必须是数字") from None
    if not result.is_finite() or result <= 0 or not -307 <= result.adjusted() <= 307:
        raise ValueError(f"{field} 必须是 Excel 可记录的有限正数")
    return result


def quantity_text(quantity):
    text = format(quantity, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def comparison(category, price, factory):
    if category == BAIT:
        return BAIT_CHECK
    if category == ALT:
        return OTHER
    if category == LEAD or factory is None:
        return PENDING
    if price == factory:
        return SAME
    return CHEAPER if price < factory else HIGHER


def normalize_quote(row):
    q = dict(row)
    for key in ("supplier", "platform", "category", "item", "raw_price", "unit",
                "tier", "conversion", "source", "url"):
        q[key] = required(q, key)
    q["supplier_id"] = required(q, "supplier_id") if "supplier_id" in q else q["supplier"]
    if q["category"] not in CATEGORIES or q["platform"] not in PLATFORMS:
        raise ValueError("请核对 category 与 platform")
    if q["source"] not in PAGES or (q["source"] == "列表页线索" and q["category"] != LEAD):
        raise ValueError("请核对 source，列表页线索只能归入区间或门槛待核")
    if q["category"] == LEAD:
        if q.get("price") is not None:
            raise ValueError("待核线索 price 应为空，参考下限请填 lower_bound")
        q["price"] = None
        q["sort_price"] = (positive(q["lower_bound"], "lower_bound")
                           if q.get("lower_bound") is not None else Decimal("Infinity"))
    else:
        q["price"] = q["sort_price"] = positive(q.get("price"), "price")
    q.setdefault("identity", "未核实")
    if q["identity"] not in IDENTITIES:
        raise ValueError("请核对供应商身份 identity")
    if q["identity"] != "未核实":
        required(q, "evidence")
    for key in ("url", "supplier_url", "evidence_url"):
        if q.get(key):
            validate_url(q[key])
    q.setdefault("tax_basis", "平台默认未税出厂" if q["platform"] == "1688" else "平台默认EXW或FOB")
    return q


def page_key(url):
    """Ignore tracking and selected SKU, while preserving product/search IDs."""
    parts = urlsplit(url)
    query = sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                   if k.lower() not in ("spm", "skuid", "sku_id", "traceid")
                   and not k.lower().startswith("utm_"))
    return parts.netloc.lower(), parts.path.rstrip("/"), tuple(query)


def collect_visits(product, quotes):
    visits, seen = [], set()
    for row in records(product, "visits") if "visits" in product else []:
        visit = {k: required(row, k) for k in ("platform", "kind", "status", "url", "note")}
        if visit["kind"] not in (*PAGES.values(), "查证入口", "备用链接"):
            raise ValueError("未知的访问类型 kind")
        if visit["status"] not in ("已核", "受阻", "待手动查看"):
            raise ValueError("未知的访问状态 status")
        validate_url(visit["url"])
        if visit["status"] == "已核":
            seen.add((visit["platform"], visit["kind"], page_key(visit["url"])))
        visits.append(visit)
    # An inspected page can contribute multiple SKU rows, but only one visit.
    for q in quotes:
        kind = PAGES[q["source"]]
        key = (q["platform"], kind, page_key(q["url"]))
        if key not in seen:
            seen.add(key)
            visits.append(dict(platform=q["platform"], kind=kind, status="已核", url=q["url"],
                               note=f'{q["supplier"]} · {q["source"]}'))
    return visits


def sampled_suppliers(quotes):
    """Count recorded businesses checked beyond a listing, before price isolation."""
    return len({q["supplier_id"] for q in quotes if q["source"] != "列表页线索"})


def scope(platform, visits, quotes):
    pages = [v for v in visits if v["platform"] == platform and v["kind"] != "查证入口"]
    checked = [v for v in pages if v["status"] == "已核"]
    details = {page_key(v["url"]) for v in checked if v["kind"] == "详情页"}
    others = {page_key(v["url"]) for v in checked if v["kind"] in ("列表页", "介绍页")}
    items = [q for q in quotes if q["platform"] == platform]
    suppliers = {q["supplier_id"] for q in items if q["category"] == MAIN}
    gaps = Counter(v["status"] for v in pages if v["status"] != "已核")
    note = "、".join(f"{k} {n} 条" for k, n in gaps.items())
    if not note:
        note = "未记录受阻" if checked else "无实查记录"
    return dict(platform=platform, details=len(details), others=len(others), items=len(items),
                sampled_suppliers=sampled_suppliers(items), suppliers=len(suppliers), note=note)


def quote_order(quote):
    return CATEGORIES.index(quote["category"]), quote["sort_price"]


def research(product, keep_outliers=False):
    for key in ("date", "factory_name", "product", "spec", "unit", "currency"):
        required(product, key)
    date.fromisoformat(product["date"])
    quantity = positive(product.get("quantity"), "quantity")
    tax_inclusive = product.get("factory_tax_inclusive_price")
    if tax_inclusive is not None:
        if product.get("factory_price") is not None:
            raise ValueError("已提供未税 factory_price 时请勿同时填写 factory_tax_inclusive_price；已有明确税率请先拆出未税单价填入 factory_price")
        raw_factory = positive(tax_inclusive, "factory_tax_inclusive_price")
    else:
        raw_factory = product["factory_price"]
        if raw_factory is not None:
            raw_factory = positive(raw_factory, "factory_price")
    unverified = product.get("basis_unverified", False)
    if not isinstance(unverified, bool):
        raise ValueError("basis_unverified 应为布尔值")

    quotes = []
    for i, row in enumerate(records(product, "quotes"), 1):
        try:
            q = normalize_quote(row)
        except ValueError as error:
            raise ValueError(f"报价 {i} · {error}") from error
        if q["supplier"] == product["factory_name"].strip() or q["supplier_id"] == product.get("factory_id"):
            continue
        quotes.append(q)
    visits = collect_visits(product, quotes)
    # Represent a business by the cheapest eligible offer in its best category.
    # Keep all offers for the detail sheet, including those under other categories.
    representatives = {}
    for q in sorted(quotes, key=quote_order):
        representatives.setdefault(q["supplier_id"], q)
    contacts = list(representatives.values())
    candidates = [q for q in contacts if q["category"] == MAIN]
    metrics = price_median.summarize(raw_factory, [q["price"] for q in candidates],
                                     unverified, keep_outliers=keep_outliers,
                                     factory_tax_inclusive=tax_inclusive is not None)
    effective = metrics["effective_factory_price"]
    factory = Decimal(effective) if effective is not None else None
    # The calculator removes a single sorted prefix. Match by business, not
    # price, so neither another SKU nor another store can re-enter the pool.
    k = metrics["suspected_bait_count"]
    isolated = {q["supplier_id"] for q in candidates[:k]}
    for q in quotes:
        if q["category"] == MAIN and q["supplier_id"] in isolated:
            q["category"] = BAIT
            q["notes"] = "同一主体的代表价触发低价断层，已自动隔离。" + (q.get("notes") or "")
        q["compare"] = comparison(q["category"], q["price"], factory)
    pool = candidates[k:]
    contacts.sort(key=quote_order)
    quotes.sort(key=quote_order)
    floor_rank = metrics["trusted_floor_index"]
    benchmark = pool[floor_rank - 1] if floor_rank else None
    conclusion = metrics["conclusion"]
    blocked = sorted({v["platform"] for v in visits if v["status"] == "受阻"})
    if not pool and blocked and not any(
        v["status"] == "已核" and v["kind"] in ("详情页", "介绍页") for v in visits
    ):
        conclusion = f'访问受阻，尚未核到可比价（{"、".join(blocked)}）'
    counts = Counter(q["category"] for q in contacts)
    levels = (f'真同行里：比我方便宜 {metrics["cheaper_count"]} 家 ｜ 与我方持平 {metrics["equal_count"]} 家 ｜ '
              f'比我方贵 {metrics["dearer_count"]} 家' if factory is not None else "缺我方未税价，暂无法算谁便宜谁贵")
    distribution = (f'{levels} ｜ ⚠️ 疑似假低价（已隔离） {counts[BAIT]} 家 ｜ '
                    f'材质不同替代 {counts[ALT]} 家 ｜ 起订量不符/待核实 {counts[LEAD]} 家'
                    f'（共查了 {len(contacts)} 家公司 / {len(quotes)} 条报价）')
    stats = [scope(p, visits, quotes) for p in PLATFORMS]
    return dict(factory=factory, quantity=quantity, price_unit=f'{product["currency"]}/{product["unit"]}',
                contacts=contacts, quotes=quotes, visits=visits,
                pool=pool, benchmark=benchmark, metrics=metrics, conclusion=conclusion,
                distribution=distribution, isolated_supplier_count=counts[BAIT], stats=stats)


def table(name, headers, widths, hint, color, multi):
    if multi:
        headers += ("产品与采购量",)
        widths.append(42)
    sheet = Sheet(name, widths, frozen_rows=HEADER_ROW, frozen_cols=3, color=color)
    # Wrap the explanation near the frozen columns, within the opening view.
    end = min(8, len(widths))
    rest = [Cell(None, "note", len(widths) - end)] if end < len(widths) else []
    sheet.row(jump(f"{name}   ·   返回调研结论", HOME, 1, 3, "nav"),
              Cell(hint, "note", end - 3), *rest, height=48)
    sheet.filter_row = sheet.next_row
    sheet.row(*headers, style="header", height=48)
    return sheet


def near_threshold(rate):
    return any(0 < abs(rate - cutoff) <= Decimal("0.00005")
               for cutoff in (0, Decimal("0.02")))


def signed(value, style="delta", span=1):
    if value is None:
        return Cell(None, style, span)
    if style == "rate" and near_threshold(value):
        style = "precise"
    suffix = "-" if value < 0 else "+" if value > 0 else ""
    return Cell(value, style + suffix, span)


def prices(q, factory):
    price = q["price"]
    delta = price - factory if price is not None and factory is not None and q["category"] != BAIT else None
    return Cell(price, "money"), signed(delta), signed(delta / factory if delta is not None else None, "rate")


def comparison_cell(q):
    style = {CHEAPER: "good", SAME: "muted", HIGHER: "bad", OTHER: "label",
             PENDING: "check", BAIT_CHECK: "check"}
    return Cell(q["compare"], style[q["compare"]])


def priority(q, rank):
    if q["category"] == BAIT:
        return "疑似假价（已标黄）"
    if q["category"] == ALT:
        return "材质不同（仅参考）"
    if q["category"] == LEAD:
        return "价格未定（需问客服）"
    if q["compare"] == HIGHER:
        return "比我贵（仅对照）"
    return "先问这家" if rank <= 3 else "备选对比"


def question(q):
    defaults = {MAIN: "按这个数量买，未税出厂单价多少？包含哪些配件，还要另付哪些费用？",
                ALT: "换成这种材质有多耐用？按同样数量买，未税单价多少？",
                BAIT: "按这个数量和网页上的价格，能买到完整产品并发货吗？还要补差价吗？",
                LEAD: "这个规格按我们要的数量能起订吗？完整产品的未税单价多少？"}
    return q.get("question") or defaults[q["category"]]


def add_tables(sheets, product, report, group):
    home, contacts, details, access = sheets
    factory = report["factory"]
    home_row = home.next_row
    # Allocate both sides before writing, as the two sort orders differ.
    by_supplier = {}
    for row, q in enumerate(report["contacts"], contacts.next_row):
        q["q_row"], q["qid"] = row, f"Q{row - HEADER_ROW:03d}"
        by_supplier[q["supplier_id"]] = q
    for row, q in enumerate(report["quotes"], details.next_row):
        q["p_row"], q["pid"] = row, f"P{row - HEADER_ROW:03d}"
        representative = by_supplier[q["supplier_id"]]
        notes = q.get("notes") or "—"
        details.row(
            q["pid"], q["category"], comparison_cell(q), q["platform"], q["supplier"], q["item"],
            q["raw_price"], q["unit"], q["tier"], q["conversion"], *prices(q, factory),
            Cell(notes, "check" if "注意" in notes else "text"), q["tax_basis"], q["source"],
            jump(representative["qid"], CONTACTS, representative["q_row"]),
            external("查看商品", q["url"]), external("查看供应商", q.get("supplier_url")),
            product["date"], *group, height=48, warning=q["category"] == BAIT)
    for rank, q in enumerate(report["contacts"], 1):
        contacts.row(
            q["qid"], priority(q, rank), comparison_cell(q), q["category"], q["supplier"], q["platform"],
            *prices(q, factory), f'{q["raw_price"]} · {q["tier"]}', external("查看商品", q["url"]),
            q["identity"], q.get("evidence") or "—", external("查证身份", q.get("evidence_url")),
            jump(q["pid"], DETAILS, q["p_row"]), question(q), None, *group, height=48,
            warning=q["category"] == BAIT)
    access_rows = {}
    for v in report["visits"]:
        access_rows.setdefault(v["platform"], access.next_row)
        access.row(v["platform"], v["kind"], Cell(v["status"], "good" if v["status"] == "已核" else "check"),
                   v["note"], external("打开页面", v["url"]), jump("调研结论", HOME, home_row), *group, height=40)
    return access_rows


def verdict_style(metrics):
    if metrics["highlight_red"]:
        return "tier3_red"
    return {1: "tier1", 2: "tier2", 3: "tier3"}.get(metrics["tier"], "muted")


def advice(report):
    metrics = report["metrics"]
    if report["factory"] is None:
        return "缺少你手里的厂家未税单价，本轮只看市场价。拿到报价后更新调研记录，重新生成工作簿再比较。"
    if not report["pool"]:
        return "本轮还没找到能直接对比的实价。请看看《待询价名单》里的待核商家，或核对《访问与受阻记录》。"
    if metrics["tier"] is None:
        return ("一档/二档/三档不适用 · 只找到 1–2 家能直接比的同行，样本太少，"
                "先在下方逐家看我方贵了还是省了，暂不画平均线和砍价目标。")
    if metrics["tier"] == 1:
        return ("一档 · 你手里的厂家报价已经达到市面上最便宜那拨真工厂的水平（≤前25%真底价），"
                "很有优势，建议直接重点谈合作！")
    if metrics["tier"] == 2:
        return (f'二档 · 你手里的厂家报价比市场平均价便宜，不算坑人，但还有 {metrics["cheaper_count"]} 家真同行更便宜。'
                "建议边谈配合度，边拿下面便宜同行把原厂往「砍价目标价」压一压。")
    # A tie at the median can mean fewer than half actually charge less.
    comparison = ("比市面上至少一半同行都贵" if metrics["cheaper_count"] * 2 >= len(report["pool"])
                  else "跟市场中间价持平")
    return (f"三档 · 你手里的厂家报价{comparison}，没价格优势！"
            "如果原厂不肯降到「砍价目标价」，建议直接去《待询价名单》找排前面的便宜工厂谈。")


def action(report):
    metrics = report["metrics"]
    suggestion = advice(report)
    if metrics["factory_price_mode"] != price_median.CN_TAX_ESTIMATE:
        return suggestion

    raw = Decimal(metrics["raw_factory_price"])
    effective = report["factory"]
    quote = f'原厂报含税 {raw:.2f} {report["price_unit"]}（未写税点）'
    if metrics["factory_tax_rate_sensitive"]:
        # A change at 0% need not mean that the whole 1%–3% range changes tier.
        at_three = (raw > Decimal(metrics["trusted_floor_price"]) * Decimal("1.03")
                    if metrics["tier"] == 1 else raw >= Decimal(metrics["median"]) * Decimal("1.03"))
        risk = "若只开 1%–3% 普票则会掉档" if at_three else "按不扣税算会掉档"
        return (f"⚠️ {quote}：按 13% 专票折未税 {effective:.2f} 算属当前档位，但{risk}，"
                f"请务必向原厂问清开票税点！{suggestion}")
    prefix = f"{quote}，按最高 13% 增值税保底折未税 {effective:.2f} 对比"
    if metrics["tier"] is None:
        return f"{prefix}，样本不足，暂不判断税点是否影响档位。{suggestion}"
    return f"{prefix}，税点高低不改变本结论：{suggestion}"


def highlights(report):
    pool, metrics = report["pool"], report["metrics"]
    if not pool:
        return [q for q in report["contacts"] if q["category"] != BAIT][:5]
    if metrics["narrow_tax_band"] and metrics["tier"] == 2 and len(pool) > 5:
        # Keep the first three and include the middle one or two, still in order.
        end = len(pool) // 2 + 1
        if end > 5:
            middle = pool[(len(pool) - 1) // 2:end]
            return pool[:5 - len(middle)] + middle
    return pool[:5]


def reason(q, report):
    if q["category"] != MAIN or report["factory"] is None:
        return f'{q["category"]} · {question(q)}'
    pool, metrics = report["pool"], report["metrics"]
    if len(pool) < 3:
        pair = metrics["peer_comparisons"][pool.index(q)]
        delta = Decimal(pair["difference"])
        if not delta:
            return "我方跟他家同价。 " + question(q)
        direction = "贵" if delta > 0 else "便宜"
        percent = Decimal(pair["difference_percent"])
        digits = min(8, -percent.normalize().as_tuple().exponent) if near_threshold(percent / 100) else 2
        rate = f"{percent:+.{digits}f}"
        return f"我方比他家{direction}（{delta:+,.2f}，{rate}%）。" + question(q)
    if metrics["narrow_tax_band"]:
        if metrics["tier"] == 2 and q in pool[(len(pool) - 1) // 2:len(pool) // 2 + 1]:
            return "价格排在中间 · 优先核对未税出厂价、港口杂费和主要配置。"
        if metrics["tier"] == 1 and q in pool[:2]:
            return "报价靠前 · 优先核对未税出厂价、运费和主要配置。"
    if q == pool[0]:
        return "全场最便宜的真同行 · " + question(q)
    if q == report["benchmark"]:
        return "便宜厂代表 · " + question(q)
    return f'{q["compare"]} · {question(q)}'


def home_comparison(factory, benchmark, span=1):
    """Every summary row measures our premium or saving against the peer price."""
    price = Decimal(benchmark) if benchmark is not None else None
    delta = factory - price if factory is not None and price is not None else None
    rate = delta / price if delta is not None else None
    return Cell(price, "money"), signed(delta, span=span), signed(rate, "rate", span=span)


def add_overview(home, product, report, index):
    metrics, pool = report["metrics"], report["pool"]
    factory, qty = report["factory"], report["quantity"]
    amount = quantity_text(qty)
    unit = product["unit"]
    price_label, total_label = "厂家给我的单价（未税）", "这批货总价（未税）"
    if metrics["factory_price_mode"] == price_median.CN_TAX_ESTIMATE:
        price_label = f'厂家单价（原报含税 {Decimal(metrics["raw_factory_price"]):.2f}，按13%折未税）'
        total_label = "这批货总价（按13%折未税）"
    home.row(Cell(f'{index:02d}   {product["product"]}   ｜   {product["spec"]}', "section", 6),
             Cell(f'查询日期   {product["date"]}', "section", 2), height=36)
    home.row(Cell("我对接的厂家", "label", 2), "打算买多少", "报价单位",
             Cell(price_label, "label", 2), Cell(total_label, "label", 2), style="label")
    home.row(Cell(product["factory_name"], "strong", 2), f"{amount} {unit}", report["price_unit"],
             Cell(factory, "money", 2), Cell(factory * qty if factory else None, "money", 2),
             style="strong", height=34)
    home.row(Cell("最终结论（有没有优势）", "header", 3), "能直接比的同行数", "市场平均价（中间水平）",
             "我方贵了/省了多少（+贵/-省）", "贵了/省了百分之几", "跟原厂砍价目标价", style="header", height=48)
    target = metrics["negotiation_target_price"]
    home.row(Cell(report["conclusion"], verdict_style(metrics), 3), Cell(len(pool), "count"),
             *home_comparison(factory, metrics["median"]),
             Cell(Decimal(target) if target else None, "money"), height=58)
    home.row(Cell("便宜厂代表（排前25%的真工厂）", "label", 3), "便宜排第几", "同行真底价（前25%低价线）",
             "我方比底价贵/省多少（+贵/-省）", "比底价贵/省百分之几", "点看这条报价", style="label", height=45)
    benchmark = report["benchmark"]
    rank = metrics["trusted_floor_index"]
    home.row(jump(benchmark["supplier"], CONTACTS, benchmark["q_row"], 3)
             if benchmark else Cell("—", "muted", 3),
             Cell(f"第 {rank} 低" if rank else "—", "count"),
             *home_comparison(factory, metrics["trusted_floor_price"]),
             jump(benchmark["pid"], DETAILS, benchmark["p_row"]) if benchmark else "—", height=34)
    home.row(Cell("全场最便宜的真同行", "label", 3), "他家折算单价",
             Cell("我方比最低价贵/省多少（+贵/-省）", "label", 2),
             Cell("比最低价贵/省百分之几", "label", 2), style="label")
    low = pool[0] if pool else None
    home.row(jump(low["supplier"], CONTACTS, low["q_row"], 3) if low else Cell("—", "muted", 3),
             *home_comparison(factory, low["price"] if low else None, span=2), height=34)
    home.row(Cell(report["distribution"], "count", 8), height=58)
    check = metrics["tier"] is None or metrics["factory_tax_rate_sensitive"]
    home.row(Cell(action(report), "check" if check else "note", 8), height=45)
    home.row(Cell("建议先找这几家问价", "header", 2), "他家折算单价",
             Cell("为什么找他 & 问什么话", "header", 3), "去名单看", "去明细看", style="header")
    recommended = highlights(report)
    for q in recommended:
        home.row(Cell(q["supplier"], "strong", 2), Cell(q["price"], "money"),
                 Cell(reason(q, report), "note", 3), jump(q["qid"], CONTACTS, q["q_row"]),
                 jump(q["pid"], DETAILS, q["p_row"]))
    # Reserve rows 14–18 even for a short list so the copyable text stays at row 19.
    for _ in range(5 - len(recommended)):
        home.row(Cell(None, "note", 8), height=4)
    message = product.get("inquiry") or (
        f'你好，想采购 {amount} {unit}{product["product"]}（{product["spec"]}）。'
        "请报这个数量的未税出厂单价，列明包含的主要配件、起订量和另收的运费，谢谢。")
    home.row(Cell("发给工厂的询价话术\n（直接复制发送）", "label"), Cell(message, "copy", 7), height=48)


def add_scope(home, sections):
    home.row(Cell("三个平台一共查了多少家？（点进商品详情页核实过的才算数）", "section", 8))
    home.filter_row = home.next_row
    home.row("平台", "点进详情页数", "列表/介绍页数", "记下的报价条数", "能直接比的家数",
             "查了几家店 & 有无受阻", "点看记录", "产品与采购量", style="header", height=45)
    for label, home_row, stats, access_rows in sections:
        for entry in stats:
            platform = entry["platform"]
            record = (jump("查看记录", ACCESS, access_rows[platform])
                      if platform in access_rows else "—")
            coverage = f'实查 {entry["sampled_suppliers"]} 家\n{entry["note"]}'
            home.row(platform, entry["details"], entry["others"], entry["items"],
                     entry["suppliers"], Cell(coverage, "note"), record,
                     jump(label, HOME, home_row), style="strong")


def build_workbook(data, output, keep_outliers=False):
    if not isinstance(data, dict):
        raise ValueError("输入应为含 products 的 JSON 对象")
    products = records(data, "products")
    if not products:
        raise ValueError("products 至少包含一个款型和数量档")
    multi = len(products) > 1
    home = Sheet(HOME, [25, 18, 18, 19, 23, 28, 22, 21], color="102F4B")
    title = "厂家报价有没有优势？（一眼看结论）"
    if keep_outliers:
        title += "    ·    已关闭低价断层自动隔离"
    home.row(Cell(title, "title", 5),
             *(jump(title, title, HEADER_ROW, style="nav") for title in (CONTACTS, DETAILS, ACCESS)),
             height=42)
    hint = ("每行代表同行报价：绿色负数（如 -15.00）= 这家同行比我方便宜；"
            "红色正数（如 +20.00）= 这家同行比我方贵；浅黄底色 = 疑似假低价（已踢出算账池）。")
    if multi:
        hint += " 先按最后一列「产品与采购量」筛选再对比。"
    contacts = table(CONTACTS, CONTACT_HEADERS,
                     [14, 24, 19, 22, 30, 17, 23, 32, 22, 32, 19, 25, 48, 19, 19, 50, 35],
                     "一家公司只留最便宜的一条代表价。 " + hint, "10665F", multi)
    details = table(DETAILS, DETAIL_HEADERS,
                    [14, 22, 19, 17, 30, 38, 24, 15, 31, 48, 19, 32, 22, 40, 26, 21, 19, 19, 20, 18],
                    "保留查到的所有规格（SKU）原价明细。 " + hint, "1456AC", multi)
    access = table(ACCESS, ACCESS_HEADERS, [23, 18, 20, 66, 19, 21],
                   "只有点进商品详情页核实过的才计入实查页数。遇到未打开或待确认的链接可点右侧直接查看。",
                   "B8751C", multi)
    sheets = (home, contacts, details, access)
    results, sections = [], []
    with localcontext() as context:
        context.prec = 60
        for index, product in enumerate(products, 1):
            try:
                report = research(product, keep_outliers=keep_outliers)
                label = (f'{index:02d} · {product["product"]} · {quantity_text(report["quantity"])} '
                         f'{product["unit"]} · {product["currency"]}')
                access_rows = add_tables(sheets, product, report, [label] if multi else [])
                sections.append((label, home.next_row, report["stats"], access_rows))
                add_overview(home, product, report, index)
            except (KeyError, ValueError, TypeError) as error:
                raise ValueError(f"产品 {index} · {error}") from error
            results.append(dict(product=label, conclusion=report["conclusion"],
                                lowest_supplier=report["pool"][0]["supplier"] if report["pool"] else None,
                                trusted_floor_supplier=(report["benchmark"]["supplier"]
                                                        if report["benchmark"] else None),
                                sampled_suppliers=sampled_suppliers(report["quotes"]),
                                isolated_supplier_count=report["isolated_supplier_count"],
                                distribution=report["distribution"], platforms=report["stats"],
                                metrics=report["metrics"]))
    add_scope(home, sections)
    write_xlsx(output, sheets)
    return results


def same_file(source, output):
    if output.exists() and os.path.samefile(source, output):
        return True
    source_path = os.path.normcase(str(source.resolve()))
    output_path = os.path.normcase(str(output.resolve()))
    # macOS normcase preserves case even on case-insensitive APFS volumes.
    if sys.platform == "darwin":
        return source_path.casefold() == output_path.casefold()
    return source_path == output_path


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="UTF-8 JSON，结构见 examples/synthetic-workbook.json")
    parser.add_argument("--output", type=Path, required=True, help="输出 .xlsx 文件")
    parser.add_argument("--json", action="store_true", help="同时在终端输出逐款统计与判定 JSON")
    parser.add_argument("--keep-outliers", action="store_true",
                        help="仅关闭孤例断层自动隔离，仍隔离显式标记的疑似引流假价")
    args = parser.parse_args()
    try:
        if args.output.suffix.lower() != ".xlsx" or same_file(args.input, args.output):
            raise ValueError("请指定单独的 .xlsx 输出文件")
        data = json.loads(args.input.read_text(encoding="utf-8-sig"), parse_float=Decimal)
        results = build_workbook(data, args.output, keep_outliers=args.keep_outliers)
    except (OSError, ValueError, ArithmeticError) as error:
        parser.error(str(error))
    if args.json:
        print(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
