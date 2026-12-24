"""End-to-end calculations and readback with fictional quotes and no site packages."""

from collections import Counter
from copy import deepcopy
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/synthetic-workbook.json"
PYTHON = [sys.executable, "-I", "-B", "-S"]
BUILDER = ROOT / "scripts/build_price_workbook.py"
READER = ROOT / "scripts/read_xlsx_stdlib.py"
CALCULATOR = ROOT / "scripts/price_median.py"
CONSOLE_ENCODINGS = ("cp936", "cp1252", "ascii")
SHEETS = ["调研结论", "待询价名单", "平台价格明细", "访问与受阻记录"]


class WorkbookTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory(dir=ROOT / "tests")
        self.addCleanup(self.folder.cleanup)
        self.source = Path(self.folder.name) / "虚构输入.json"
        self.output = self.source.with_suffix(".xlsx")
        self.product = json.loads(EXAMPLE.read_text(encoding="utf-8-sig"))["products"][0]

    def run_builder(self, *products, flags=()):
        self.source.write_text(json.dumps({"products": products}, ensure_ascii=False), encoding="utf-8")
        return subprocess.run([*PYTHON, BUILDER, self.source, "--output", self.output, "--json", *flags],
                              capture_output=True, text=True, encoding="utf-8")

    def run_cli(self, codepage, script, *args, status=0):
        # -I ignores PYTHONIOENCODING. Keep the pipes and decode strictly as UTF-8.
        run = subprocess.run(
            [sys.executable, "-B", "-S", script, *args],
            env=dict(os.environ, PYTHONIOENCODING=codepage, LC_ALL="C"),
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(run.returncode, status, run.stderr)
        self.assertNotIn("Traceback", run.stderr)
        if status:
            self.assertEqual(run.stdout, "")
            return run.stderr
        self.assertEqual(run.stderr, "")
        return run.stdout

    def test_windows_console_build_read_and_calculate(self):
        data = EXAMPLE.read_text(encoding="utf-8-sig").replace("\n", "\r\n")
        self.source.write_bytes(data.encode("utf-8-sig"))
        for codepage in CONSOLE_ENCODINGS:
            with self.subTest(codepage=codepage):
                output = self.run_cli(codepage, BUILDER, self.source, "--output", self.output, "--json")
                self.assertIn("⚠️ 疑似假低价", output)
                distribution = json.loads(output)[0]["distribution"]
                args = (self.output, "--sheet", "调研结论")
                text = self.run_cli(codepage, READER, *args)
                self.assertIn("[1] 调研结论", text)
                self.assertIn(distribution, text)
                raw = self.run_cli(codepage, READER, *args, "--json")
                self.assertIn("⚠️ 疑似假低价", raw)
                sheet, = json.loads(raw)["sheets"]
                self.assertEqual(sheet["name"], "调研结论")
                cells = {k: v for row in sheet["rows"] for k, v in row["cells"].items()}
                self.assertEqual(cells["A11"], distribution)
                result = self.run_cli(codepage, CALCULATOR, "100", "85", "90", "115")
                self.assertIn("无价格优势", result)
                self.assertEqual(json.loads(result)["conclusion"], "无价格优势（明显偏贵）")

    def test_windows_console_help_and_errors(self):
        for codepage in CONSOLE_ENCODINGS:
            for script, help_text, args, error in (
                (READER, "--list-sheets", (EXAMPLE.with_suffix(".xlsx"), "--sheet", "不存在⚠️"), "不存在⚠️"),
                (CALCULATOR, "厂家未税价", (), "请提供厂家价"),
                (BUILDER, "核价记录", (EXAMPLE, "--output", self.source), "请指定单独的 .xlsx 输出文件"),
            ):
                with self.subTest(codepage=codepage, script=script.name):
                    self.assertIn(help_text, self.run_cli(codepage, script, "--help"))
                    self.assertIn(error, self.run_cli(codepage, script, *args, status=2))

    def test_windows_bom_and_cell_line_endings_match_lf_xml(self):
        def build_parts(newline, encoding):
            self.product["quotes"][0]["notes"] = newline.join(("第一行", "第二行", "第三行"))
            data = json.dumps({"products": [self.product]}, ensure_ascii=False, indent=2)
            # Control both physical JSON line endings and the escaped cell value.
            self.source.write_bytes(data.replace("\n", newline).encode(encoding))
            self.run_cli("cp936", BUILDER, self.source, "--output", self.output)
            with ZipFile(self.output) as book:
                return {name: book.read(name) for name in book.namelist()}

        expected = build_parts("\n", "utf-8")
        self.assertIn("第一行\n第二行\n第三行".encode("utf-8"), expected["xl/worksheets/sheet3.xml"])
        for newline in ("\r\n", "\r"):
            with self.subTest(newline=newline):
                actual = build_parts(newline, "utf-8-sig")
                self.assertEqual(actual.keys(), expected.keys())
                for name in expected:
                    self.assertEqual(actual[name], expected[name], name)

    def test_output_cannot_overwrite_input_through_alias(self):
        source = self.output.with_name("input.xlsx")
        original = EXAMPLE.read_bytes()
        source.write_bytes(original)
        alias = source.with_name("alias.xlsx")
        os.link(source, alias)
        outputs = [source, alias]
        upper = source.with_name("INPUT.xlsx")
        if sys.platform == "darwin" or os.name == "nt" or upper.exists():
            outputs.append(upper)
        for output in outputs:
            with self.subTest(output=output.name):
                run = self.run_cli("cp1252", BUILDER, source, "--output", output, status=2)
                self.assertIn("请指定单独的 .xlsx 输出文件", run)
                self.assertEqual(source.read_bytes(), original)

    def build(self, *products, flags=()):
        run = self.run_builder(*(products or [self.product]), flags=flags)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.summaries = json.loads(run.stdout)
        with ZipFile(self.output) as book:
            self.assertIsNone(book.testzip())
            meta = ET.fromstring(book.read("xl/workbook.xml"))
            self.assertEqual(meta.find("{*}bookViews/{*}workbookView").get("activeTab"), "0")
            self.pages = [ET.fromstring(book.read(f"xl/worksheets/sheet{i}.xml")) for i in range(1, 5)]
            self.styles = ET.fromstring(book.read("xl/styles.xml"))
            for page in self.pages:
                self.assertEqual(page.find(".//{*}pane").get("state"), "frozen")
                self.assertIsNotNone(page.find("{*}autoFilter"))
                self.assertIsNone(page.find(".//{*}f"))
                self.assertIsNone(page.find(".//{*}dataValidations"))
                self.assertIsNone(page.find(".//{*}dataValidation"))
                self.assertTrue(page.findall(".//{*}hyperlink[@location]"))
            for name in book.namelist():
                if name.startswith("xl/worksheets/_rels/"):
                    for link in ET.fromstring(book.read(name)):
                        self.assertEqual(link.get("TargetMode"), "External")
        read = subprocess.check_output([*PYTHON, READER, self.output, "--json"], text=True, encoding="utf-8")
        sheets = json.loads(read)["sheets"]
        self.assertEqual([s["name"] for s in sheets], SHEETS)
        self.home, self.contacts, self.details, self.visits = [
            {k: v for row in sheet["rows"] for k, v in row["cells"].items()} for sheet in sheets
        ]
        # The number of recommendations and warnings before the scope table varies.
        self.scope = [[r["cells"][col + str(r["row"])] for col in "ABCDE"]
                      for r in sheets[0]["rows"]
                      if r["cells"].get("A" + str(r["row"])) in ("1688", "阿里国际站", "中国制造网")]

    def style(self, sheet, ref):
        cell = self.pages[sheet - 1].find(f".//{{*}}c[@r='{ref}']")
        return self.styles.find("{*}cellXfs")[int(cell.get("s"))]

    def colors(self, sheet, ref):
        style = self.style(sheet, ref)
        font = self.styles.find("{*}fonts")[int(style.get("fontId"))]
        fill = self.styles.find("{*}fills")[int(style.get("fillId"))]
        return font.find("{*}color").get("rgb"), fill.find(".//{*}fgColor").get("rgb")

    def test_plain_language_headers_and_hints(self):
        self.build()
        self.assertEqual(self.home["A1"], "厂家报价有没有优势？（一眼看结论）")
        self.assertEqual(self.home["A19"], "发给工厂的询价话术\n（直接复制发送）")
        self.assertEqual(self.home["A20"], "三个平台一共查了多少家？（点进商品详情页核实过的才算数）")
        for row, cols, expected in (
            (3, "ACDEG", ["我对接的厂家", "打算买多少", "报价单位", "厂家给我的单价（未税）", "这批货总价（未税）"]),
            (5, "ADEFGH", ["最终结论（有没有优势）", "能直接比的同行数", "市场平均价（中间水平）",
                           "我方贵了/省了多少（+贵/-省）", "贵了/省了百分之几", "跟原厂砍价目标价"]),
            (7, "ADEFGH", ["便宜厂代表（排前25%的真工厂）", "便宜排第几", "同行真底价（前25%低价线）",
                           "我方比底价贵/省多少（+贵/-省）", "比底价贵/省百分之几", "点看这条报价"]),
            (9, "ADEG", ["全场最便宜的真同行", "他家折算单价", "我方比最低价贵/省多少（+贵/-省）",
                         "比最低价贵/省百分之几"]),
            (13, "ACDGH", ["建议先找这几家问价", "他家折算单价", "为什么找他 & 问什么话", "去名单看", "去明细看"]),
            (21, "ABCDEFGH", ["平台", "点进详情页数", "列表/介绍页数", "记下的报价条数", "能直接比的家数",
                              "查了几家店 & 有无受阻", "点看记录", "产品与采购量"]),
        ):
            self.assertEqual([self.home[f"{col}{row}"] for col in cols], expected)
        hint = ("每行代表同行报价：绿色负数（如 -15.00）= 这家同行比我方便宜；"
                "红色正数（如 +20.00）= 这家同行比我方贵；浅黄底色 = 疑似假低价（已踢出算账池）。")
        self.assertEqual(self.contacts["D1"], "一家公司只留最便宜的一条代表价。 " + hint)
        self.assertEqual(self.details["D1"], "保留查到的所有规格（SKU）原价明细。 " + hint)
        self.assertEqual(self.visits["D1"], "只有点进商品详情页核实过的才计入实查页数。遇到未打开或待确认的链接可点右侧直接查看。")
        self.assertEqual([self.contacts[c + "2"] for c in "ABCDEFGHIJKLMNOPQ"], [
            "公司编号", "建议怎么处理", "跟我的厂家比", "报价归类", "同行公司/店铺名", "所在平台",
            "这家最低折算单价", "比我方便宜/贵多少（-便宜/+贵）", "便宜/贵了百分之几", "网页原价和起订量",
            "点开看商品", "是工厂还是贸易商", "怎么看出来的（执照/验厂依据）", "点看资质证据", "对应明细号",
            "找他具体问哪句话", "问完记这里（自己填）"])
        self.assertEqual([self.details[c + "2"] for c in "ABCDEFGHIJKLMNOPQRST"], [
            "明细号", "报价归类", "跟我的厂家比", "所在平台", "同行公司/店铺名", "网页商品名和规格",
            "网页写的原价", "售卖单位", "多少起卖（阶梯价）", "怎么换算成同单位的（含汇率）", "换算后单价",
            "比我方便宜/贵多少（-便宜/+贵）", "便宜/贵了百分之几", "材质厚薄/配件差在哪", "含税含运费吗",
            "价格从哪看到的", "对应公司编号", "点开看商品", "点开看店铺", "查价日期"])
        self.assertEqual([self.visits[c + "2"] for c in "ABCDEF"], [
            "平台或网站", "什么页面", "打开核实了吗", "查到了什么 / 为什么没算进来", "点开看网页", "回到首页结论"])

    def test_money_and_delta_display_two_decimals_without_rounding_stored_values(self):
        self.product.update(factory_price="125", quantity="60.500", quotes=self.product["quotes"][:1])
        self.product["quotes"][0]["price"] = "52.26886997"
        self.build()
        formats = {n.get("numFmtId"): n.get("formatCode") for n in self.styles.find("{*}numFmts")}
        self.assertEqual(formats["164"], "#,##0.00")
        self.assertEqual(formats["165"], "+#,##0.00;-#,##0.00;0.00")
        self.assertEqual(formats["166"], "+0.00%;-0.00%;0.00%")
        self.assertIn("0.00##", formats["167"])
        self.assertEqual(self.home["C4"], "60.5 片")
        self.assertIn("+72.73", self.home["D14"])
        self.assertNotIn("72.73113003", self.home["D14"])
        for i, sheet, money, delta, rate, diff in (
            (1, self.home, "D10", "E10", "G10", "72.73113003"),
            (2, self.contacts, "G3", "H3", "I3", "-72.73113003"),
            (3, self.details, "K3", "L3", "M3", "-72.73113003"),
        ):
            self.assertEqual(sheet[money], "52.26886997")
            self.assertEqual(sheet[delta], diff)
            self.assertEqual([self.style(i, c).get("numFmtId") for c in (money, delta, rate)],
                             ["164", "165", "166"])

    def test_home_uses_factory_minus_benchmark_for_all_three_rows(self):
        for factory in (80, 85, 100, 125):
            with self.subTest(factory=factory):
                self.product["factory_price"] = factory
                self.build()
                for ref, rate, price in (("F6", "G6", 115), ("F8", "G8", 90), ("E10", "G10", 85)):
                    delta = Decimal(factory - price)
                    self.assertEqual(Decimal(self.home[ref]), delta)
                    self.assertAlmostEqual(Decimal(self.home[rate]), delta / price, places=25)
                    color = "FFAD293D" if delta > 0 else "FF086141" if delta < 0 else "FF19334B"
                    self.assertEqual(self.colors(1, ref)[0], color)
                    self.assertEqual(self.colors(1, rate)[0], color)
                for sheet, ref, rate in ((self.contacts, "H3", "I3"), (self.details, "L3", "M3")):
                    self.assertEqual(Decimal(sheet[ref]), 85 - factory)
                    self.assertAlmostEqual(Decimal(sheet[rate]), Decimal(85 - factory) / factory, places=25)

    def test_full_sample_counts_numeric_columns_and_platforms(self):
        self.build()
        report = self.summaries[0]
        self.assertEqual([self.home[c] for c in ("A6", "D6", "E6", "F6", "H6", "A8", "D8", "E8", "F8")],
                         ["中等偏优（可聊可压价）", "20", "115", "-15", "90", "虚构云戊", "第 5 低", "90", "10"])
        self.assertEqual(self.home["G4"], "5000")
        self.assertEqual(report["trusted_floor_supplier"], self.home["A8"])
        self.assertEqual(report["lowest_supplier"], self.home["A10"])
        self.assertEqual([self.home[c] for c in ("A10", "D10", "E10")], ["虚构云甲", "85", "15"])
        self.assertAlmostEqual(Decimal(self.home["G10"]), Decimal(15) / 85)
        self.assertAlmostEqual(Decimal(self.home["G6"]), Decimal(-15) / 115)
        self.assertAlmostEqual(Decimal(self.home["G8"]), Decimal(10) / 90)
        self.assertEqual(self.colors(1, "A6"), ("FF674000", "FFFFE099"))
        self.assertEqual(self.home["A11"], "真同行里：比我方便宜 7 家 ｜ 与我方持平 1 家 ｜ 比我方贵 12 家 ｜ "
                         "⚠️ 疑似假低价（已隔离） 2 家 ｜ 材质不同替代 2 家 ｜ "
                         "起订量不符/待核实 2 家（共查了 26 家公司 / 31 条报价）")
        self.assertEqual(self.home["A11"], report["distribution"])
        self.assertIn("但还有 7 家真同行更便宜", self.home["A12"])
        self.assertEqual(report["isolated_supplier_count"], 2)
        self.assertEqual(report["sampled_suppliers"], 26)
        self.assertEqual([p["sampled_suppliers"] for p in report["platforms"]], [10, 10, 10])
        self.assertEqual(sum(v.startswith("实查 10 家") for v in self.home.values()), 3)
        self.assertEqual(report["metrics"]["input_peer_count"], 21)
        self.assertEqual(report["metrics"]["suspected_bait_prices"], ["12"])
        self.assertIn("请报", self.home["B19"])
        self.assertEqual(Counter(self.contacts[f"B{i}"] for i in range(3, 29)),
                         {"先问这家": 3, "备选对比": 5, "比我贵（仅对照）": 12, "材质不同（仅参考）": 2,
                          "疑似假价（已标黄）": 2, "价格未定（需问客服）": 2})
        self.assertEqual(Counter(self.contacts[f"C{i}"] for i in range(3, 29)),
                         {"比我方便宜": 7, "与我方持平": 1, "比我方贵": 12,
                          "异材质替代": 2, "疑似引流待核": 2, "待核实": 2})
        self.assertEqual(Counter(self.details[f"C{i}"] for i in range(3, 34)),
                         {"比我方便宜": 10, "与我方持平": 1, "比我方贵": 13,
                          "异材质替代": 2, "疑似引流待核": 3, "待核实": 2})
        self.assertEqual([self.contacts[f"G{i}"] for i in range(3, 27)],
                         report["metrics"]["sorted_peer_prices"] + ["55", "62", "12", "20"])
        self.assertEqual([int(self.details[f"K{i}"]) for i in range(3, 32)],
                         [85, 86, 87, 88, 90, 91, 92, 95, 96, 98, 100, 105, 107, 110, 120,
                          125, 130, 132, 135, 138, 140, 142, 145, 150, 55, 62, 12, 20, 117])
        self.assertEqual([self.details["E32"], self.details["E33"]], ["虚构岚汀", "虚构岚溪"])
        self.assertEqual(self.contacts["H3"], "-15")
        self.assertEqual(self.contacts["H10"], "0")
        self.assertEqual(self.contacts["H11"], "5")
        self.assertEqual(self.colors(2, "H3")[0], "FF086141")
        self.assertEqual(self.colors(2, "H11")[0], "FFAD293D")
        for index, columns, end in [(2, "GHI", 24), (3, "KLM", 28)]:
            for col in columns:
                for row in range(3, end + 1):
                    cell = self.pages[index - 1].find(f".//{{*}}c[@r='{col}{row}']")
                    self.assertEqual(cell.get("t"), "n")
                for row in ((27, 28) if index == 2 else (32, 33)):
                    self.assertNotIn(col + str(row), self.contacts if index == 2 else self.details)
        self.assertEqual(self.contacts["N6"], "—")
        self.assertNotIn("Q3", self.contacts)
        self.assertIn("立柱待核", self.details["N5"])
        self.assertEqual(self.colors(3, "N5"), ("FF875006", "FFFFF2CE"))
        self.assertEqual(self.scope,
                         [["1688", "12", "2", "11", "7"], ["阿里国际站", "10", "2", "10", "8"],
                          ["中国制造网", "10", "2", "10", "8"]])
        self.assertIn("受阻", self.visits.values())
        self.assertIn("查证入口", self.visits.values())

    def test_isolated_suppliers_are_yellow_in_both_tables_with_all_skus(self):
        self.product["quotes"].reverse()
        self.build()
        for index, sheet, category, columns, main, suspects in (
            (2, self.contacts, "D", "ABCDEFGHIJKLMNOPQ", 20, [25, 26]),
            (3, self.details, "B", "ABCDEFGHIJKLMNOPQRST", 24, [29, 30, 31]),
        ):
            self.assertEqual(sheet[category + "2"], "报价归类")
            actual = [sheet[category + str(i)] for i in range(3, suspects[-1] + 3)]
            self.assertEqual(actual, ["同材质可比"] * main + ["异材质低价替代"] * 2 +
                             ["疑似引流假价"] * len(suspects) + ["区间或门槛待核"] * 2)
            for row in suspects:
                self.assertEqual(sheet[f"C{row}"], "疑似引流待核")
                for col in columns:
                    self.assertEqual(self.colors(index, col + str(row))[1], "FFFFF2CE")
                for col in ("HI" if index == 2 else "LM"):
                    self.assertNotIn(col + str(row), sheet)
        self.assertEqual(self.contacts["E25"], "虚构岚桥")
        self.assertEqual(self.contacts["E26"], "虚构岚谷")
        self.assertEqual(self.details["Q29"], self.contacts["A25"])
        self.assertEqual(self.details["Q31"], self.contacts["A25"])
        self.assertIn("自动隔离", self.details["N31"])
        self.assertNotIn("虚构岚桥", self.home.values())
        self.assertNotIn("虚构岚谷", self.home.values())

    def test_keep_outliers_never_restores_explicit_bait(self):
        self.build(flags=["--keep-outliers"])
        self.assertIn("已关闭低价断层自动隔离", self.home["A1"])
        report = self.summaries[0]
        self.assertEqual(report["isolated_supplier_count"], 1)
        self.assertEqual(report["metrics"]["suspected_bait_prices"], [])
        self.assertEqual([self.home[c] for c in ("D6", "E6", "D10")], ["21", "110", "12"])
        self.assertEqual(self.contacts["C3"], "比我方便宜")
        self.assertEqual(self.contacts["G3"], "12")
        self.assertEqual(self.contacts["C26"], "疑似引流待核")
        self.assertEqual(self.contacts["G26"], "20")
        self.assertEqual(self.details["C31"], "疑似引流待核")
        self.assertEqual(self.details["K31"], "20")
        self.assertEqual(self.colors(3, "C31")[1], "FFFFF2CE")

    def test_deduplicate_before_detecting_two_isolated_or_three_clustered(self):
        template = self.product["quotes"][0]
        for grouped, isolated in (([10, 12], 2), ([10, 12, 13], 0)):
            with self.subTest(grouped=grouped):
                prices = grouped + [85, 88, 90, 110, 130, 140]
                quotes = [dict(template, supplier=f"虚构雾桥{i}", supplier_id=f"unit-{i}", price=price,
                               url=f"https://gates.example/gate-{i}") for i, price in enumerate(prices)]
                quotes.append(dict(quotes[0], platform="中国制造网", price=10, url="https://yard.example/copy"))
                self.product.update(quotes=quotes, visits=[])
                self.build()
                metrics = self.summaries[0]["metrics"]
                self.assertEqual(metrics["input_peer_count"], len(prices))
                self.assertEqual(metrics["suspected_bait_count"], isolated)
                self.assertEqual(self.contacts["G3"], str(prices[isolated]))
                self.assertEqual(self.details["K3"], str(prices[isolated]))
                self.assertEqual(self.scope[2][4], "0" if isolated else "1")
                self.assertEqual(self.home["E8"], "88" if isolated else "13")

    def test_top_tier_and_narrow_tax_prompts(self):
        self.product.update(factory_price="90")
        self.build()
        self.assertEqual(self.home["A6"], "王牌底价优势")
        self.assertIn("一档 · 你手里的厂家报价已经达到", self.home["A12"])
        self.assertEqual(self.colors(1, "A6"), ("FFFFFFFF", "FF086141"))
        self.assertIn("比我方便宜 4 家 ｜ 与我方持平 1 家 ｜ 比我方贵 15 家", self.home["A11"])
        self.product.update(basis_unverified=True)
        self.build()
        self.assertIn("王牌底价优势（处于税运窄缝", self.home["A6"])
        self.assertIn("优先核对", self.home["D14"])
        self.assertEqual(self.colors(1, "A6")[1], "FF086141")

    def test_third_tier_and_high_precision_thresholds(self):
        for factory, red in (("115", False), ("117.2999", False), ("117.30", True), ("120", True)):
            with self.subTest(factory=factory):
                self.product.update(factory_price=factory)
                self.build()
                self.assertEqual(self.home["A6"], "无价格优势（明显偏贵）" if red else "无价格优势（略贵或持平）")
                self.assertEqual(self.colors(1, "A6")[1], "FFFFCDD2" if red else "FFFFE5E7")
                self.assertEqual(self.summaries[0]["metrics"]["highlight_red"], red)
                self.assertIn("三档 · 你手里的厂家报价比市面上至少一半同行都贵", self.home["A12"])
                if factory == "117.2999":
                    self.assertLess(Decimal(self.home["G6"]), Decimal("0.02"))
                    self.assertEqual(self.style(1, "G6").get("numFmtId"), "167")
                else:
                    self.assertEqual(self.style(1, "G6").get("numFmtId"), "166")

    def test_minimum_and_individual_rates_near_zero_and_two_percent(self):
        self.product["quotes"] = [dict(self.product["quotes"][0], price="100")]
        for factory, fmt in (("99.995", "167"), ("100", "166"), ("100.005", "167"),
                             ("100.0051", "166"), ("101.999", "167"), ("102", "166"),
                             ("102.005", "167"), ("102.0051", "166")):
            with self.subTest(factory=factory):
                self.product["factory_price"] = factory
                self.build()
                self.assertEqual(self.style(1, "G10").get("numFmtId"), fmt)
                self.assertEqual(self.home["A19"], "发给工厂的询价话术\n（直接复制发送）")
                if factory == "101.999":
                    self.assertIn("+1.999%", self.home["D14"])
                    self.assertNotIn("+2.00%", self.home["D14"])

    def test_explicit_1688_opt_out_disclosed_in_both_sheets(self):
        notice = "应用户要求本轮未查 1688（仅覆盖外贸平台）"
        spec = self.product["spec"]
        inquiry = f"请报 50 片{spec}的未税出厂单价。"
        self.product.update(
            spec=f"{spec}\n{notice}", inquiry=inquiry,
            quotes=[q for q in self.product["quotes"] if q["platform"] != "1688"],
            visits=[dict(platform="1688", kind="备用链接", status="待手动查看",
                         url="https://yard.example/domestic", note=notice)],
        )
        self.build()
        self.assertIn(f"{spec}\n{notice}", self.home["A2"])
        self.assertIn(inquiry, self.home.values())
        self.assertEqual(self.visits["D3"], notice)
        self.assertEqual(self.scope[0], ["1688", "0", "0", "0", "0"])
        self.assertEqual([p["sampled_suppliers"] for p in self.summaries[0]["platforms"]], [0, 10, 10])

    def test_no_public_price_and_blocked_only(self):
        # 只验证构建器如何显示空样本和访问缺口。实查遇阻时由 Skill 暂停交付。
        self.product.update(quotes=[], visits=[])
        self.build()
        self.assertEqual(self.home["A6"], "暂无公开标价可比")
        for ref in ("E6", "H6", "E8", "D10"):
            self.assertNotIn(ref, self.home)
        self.assertIn("0 家公司 / 0 条报价", self.home["A11"])
        self.assertIn("本轮还没找到能直接对比的实价", self.home["A12"])
        self.assertEqual(self.pages[1].find("{*}autoFilter").get("ref"), "A2:Q2")
        self.product["visits"] = [dict(platform="1688", kind="详情页", status="受阻",
                                       url="https://gate.example/item", note="登录待核")]
        self.build()
        self.assertIn("访问受阻", self.home["A6"])
        self.assertIn("1688", self.home["A6"])
        self.assertEqual(self.scope[0][1], "0")

    def test_only_pending_alternative_and_suspected_quotes(self):
        suspect, alternative, _, lead, limit = self.product["quotes"][21:26]
        lead.update(source="列表页线索", url="https://yard.example/results")
        alternative.update(source="单品介绍页")
        self.product.update(quotes=[limit, lead, alternative, suspect], visits=[])
        self.build()
        self.assertEqual(self.home["A6"], "暂无公开标价可比")
        self.assertEqual(self.home["D6"], "0")
        self.assertNotIn("D10", self.home)
        self.assertIn("疑似假低价（已隔离） 1 家 ｜ 材质不同替代 1 家 ｜ 起订量不符/待核实 2 家", self.home["A11"])
        self.assertEqual(self.contacts["G3"], "55")
        self.assertEqual(self.contacts["G4"], "20")
        self.assertNotIn("G5", self.contacts)
        self.assertNotIn("H6", self.contacts)
        self.assertEqual([p[1:3] for p in self.scope], [["0", "1"], ["1", "1"], ["1", "0"]])
        self.assertEqual(self.summaries[0]["sampled_suppliers"], 3)  # Exclude the listing-only lead.

    def test_narrow_band_retains_both_middle_suppliers(self):
        self.product.update(factory_price="110", basis_unverified=True)
        self.build()
        self.assertEqual(self.home["A6"], "中等偏优（接近中间价税运窄缝，需核 1–2 家未税口径）")
        self.assertEqual(self.home["E6"], "115")
        self.assertEqual([value for key, value in self.home.items()
                          if key.startswith("G") and value.startswith("Q")],
                         ["Q001", "Q002", "Q003", "Q010", "Q011"])

    def test_no_factory_price_and_individual_comparisons(self):
        self.product.update(factory_price=None)
        self.build()
        summary = self.summaries[0]
        self.assertEqual(summary["metrics"]["factory_price_mode"], "missing")
        self.assertEqual(summary["trusted_floor_supplier"], "虚构云戊")
        self.assertEqual([summary["metrics"][key] for key in
                          ("median", "trusted_floor_price", "trusted_floor_index", "negotiation_target_price")],
                         ["115", "90", 5, "90"])
        self.assertEqual([self.home[ref] for ref in ("A6", "E6", "H6", "A8", "D8", "E8", "H8", "A10", "D10")],
                         ["缺我方未税价，暂不判定", "115", "90", "虚构云戊", "第 5 低", "90", "P005", "虚构云甲", "85"])
        for ref, dest in (("A8", "'待询价名单'!A7"), ("H8", "'平台价格明细'!A7"), ("A10", "'待询价名单'!A3")):
            link = self.pages[0].find(f".//{{*}}hyperlink[@ref='{ref}']")
            self.assertEqual(link.get("location"), dest)
        self.assertIn("缺我方未税价，暂无法算谁便宜谁贵", self.home["A11"])
        self.assertIn("缺少你手里的厂家未税单价", self.home["A12"])
        for ref in ("E4", "G4", "F6", "G6", "F8", "G8", "E10", "G10"):
            self.assertNotIn(ref, self.home)
        self.assertEqual(self.contacts["G3"], "85")
        for sheet, cols in ((self.contacts, "HI"), (self.details, "LM")):
            self.assertEqual(sheet["C3"], "待核实")
            for col in cols:
                self.assertNotIn(col + "3", sheet)
        self.assertEqual(self.contacts["C25"], "疑似引流待核")
        for count in (2, 1):
            self.product.update(factory_price=None, quotes=self.product["quotes"][:count])
            self.build()
            self.assertEqual(self.home["A6"], "缺我方未税价，暂不判定")
            self.assertEqual(self.home["D10"], "85")
            for ref in ("E6", "H6", "E8", "E10", "G10"):
                self.assertNotIn(ref, self.home)
            self.assertIsNone(self.summaries[0]["trusted_floor_supplier"])
            self.product.update(factory_price=102)
            self.build()
            self.assertEqual(self.home["A6"], f"样本不足（仅核实 {count} 家可比同行）")
            self.assertIn("只找到 1–2 家能直接比的同行", self.home["A12"])
            for ref in ("E6", "H6", "E8"):
                self.assertNotIn(ref, self.home)
            self.assertIn("+20.00%", self.home["D14"])
            self.assertEqual(self.home["E10"], "17")
            self.assertEqual(self.home["G10"], "0.2")
            if count == 2:
                self.assertIn("+18.60%", self.home["D15"])
            self.assertEqual(self.contacts["H3"], "-17")

    def test_inclusive_quote_uses_same_estimate_on_all_three_sheets(self):
        peers = ["24", "26.58", "26.59", "44.25"]
        self.product.update(factory_price=None, factory_tax_inclusive_price="50", unit="支",
                            quotes=[dict(q, price=p) for q, p in zip(self.product["quotes"], peers)])
        self.build()
        metrics = self.summaries[0]["metrics"]
        self.assertEqual(metrics["factory_price_mode"], "cn_tax_inclusive_estimated_13pct")
        self.assertFalse(metrics["factory_tax_rate_sensitive"])
        self.assertEqual(metrics["tier"], 3)
        self.assertEqual(self.home["A6"], "无价格优势（明显偏贵）")
        self.assertEqual(self.colors(1, "A6")[1], "FFFFCDD2")
        self.assertEqual(self.home["E3"], "厂家单价（原报含税 50.00，按13%折未税）")
        self.assertEqual(self.home["G3"], "这批货总价（按13%折未税）")
        merges = {node.get("ref") for node in self.pages[0].iterfind(".//{*}mergeCell")}
        self.assertTrue({"E3:F3", "G3:H3"}.issubset(merges))
        self.assertIn("原厂报含税 50.00 CNY/支（未写税点），按最高 13% 增值税保底折未税 44.25 对比，"
                      "税点高低不改变本结论：三档", self.home["A12"])
        self.assertIn("比我方便宜 3 家 ｜ 与我方持平 0 家 ｜ 比我方贵 1 家", self.home["A11"])
        factory = Decimal(50) / Decimal("1.13")
        self.assertEqual(self.home["E4"], metrics["effective_factory_price"])
        self.assertAlmostEqual(Decimal(self.home["E4"]), factory, places=25)
        self.assertAlmostEqual(Decimal(self.home["G4"]), factory * 50, places=23)
        self.assertEqual(self.home["E6"], "26.585")
        for ref in ("E4", "G4", "E6", "E8", "H6", "D10"):
            self.assertEqual(self.style(1, ref).get("numFmtId"), "164")
        for ref, rate, price in (("F6", "G6", Decimal("26.585")), ("F8", "G8", 24), ("E10", "G10", 24)):
            self.assertAlmostEqual(Decimal(self.home[ref]), factory - price, places=25)
            self.assertAlmostEqual(Decimal(self.home[rate]), (factory - price) / price, places=25)
        for sheet, delta, rate in ((self.contacts, "H", "I"), (self.details, "L", "M")):
            for row, price in enumerate(map(Decimal, peers), 3):
                self.assertEqual(sheet[f"C{row}"], "比我方便宜" if price < factory else "比我方贵")
                self.assertAlmostEqual(Decimal(sheet[f"{delta}{row}"]), price - factory, places=25)
                self.assertAlmostEqual(Decimal(sheet[f"{rate}{row}"]), (price - factory) / factory, places=25)

    def test_inclusive_crossing_warns_and_keeps_estimated_tier(self):
        self.product.update(factory_price=None, factory_tax_inclusive_price=100)
        self.build()
        metrics = self.summaries[0]["metrics"]
        self.assertTrue(metrics["factory_tax_rate_sensitive"])
        self.assertEqual(metrics["tier"], 1)
        self.assertEqual(self.home["E8"], "90")
        self.assertEqual(self.home["A6"], "王牌底价优势（按13%扣税暂估，原厂实际税点会影响档位，请确认税率）")
        self.assertIn("⚠️ 原厂报含税 100.00 CNY/片（未写税点）：按 13% 专票折未税 88.50 算属当前档位，"
                      "但若只开 1%–3% 普票则会掉档，请务必向原厂问清开票税点！一档", self.home["A12"])
        self.assertEqual(self.colors(1, "A12")[1], "FFFFF2CE")
        self.assertEqual(self.contacts["C7"], "比我方贵")
        self.assertEqual(self.details["C7"], "比我方贵")
        self.assertEqual(self.contacts["C25"], "疑似引流待核")
        self.assertNotIn("H25", self.contacts)
        self.assertNotIn("L29", self.details)

        # An upper endpoint exactly at the median drops a tier only at 0%.
        self.product["quotes"] = [dict(q, price=p) for q, p in zip(self.product["quotes"], [85, 100, 120])]
        self.build()
        self.assertIn("中等偏优（按13%扣税暂估", self.home["A6"])
        self.assertIn("按不扣税算会掉档，请务必向原厂问清开票税点！二档", self.home["A12"])

    def test_inclusive_small_pool_and_market_only_do_not_mix_in_batch(self):
        short = dict(self.product, factory_price=None, factory_tax_inclusive_price=113,
                     quotes=self.product["quotes"][:1])
        market = dict(self.product, factory_price=None, quantity=60)
        self.build(short, market, self.product)
        self.assertIn("暂不判断税点是否影响档位", self.home["A12"])
        self.assertNotIn("税点高低不改变", self.home["A12"])
        self.assertEqual(self.contacts["H3"], "-15")
        self.assertEqual(self.home["E10"], "15")
        self.assertNotIn("E22", self.home)
        self.assertEqual(self.home["E24"], "115")
        self.assertNotIn("H4", self.contacts)
        self.assertEqual(self.home["E39"], "厂家给我的单价（未税）")
        self.assertEqual(self.home["E40"], "100")

    def test_invalid_and_conflicting_factory_prices_do_not_create_workbook(self):
        run = self.run_builder(dict(self.product, factory_tax_inclusive_price=113))
        self.assertEqual(run.returncode, 2)
        self.assertIn("已提供未税 factory_price 时请勿同时填写 factory_tax_inclusive_price；"
                      "已有明确税率请先拆出未税单价填入 factory_price", run.stderr)
        self.assertFalse(self.output.exists())
        for invalid in (0, -1, "", "NaN", "Infinity", True):
            with self.subTest(invalid=invalid):
                run = self.run_builder(dict(self.product, factory_price=None, factory_tax_inclusive_price=invalid))
                self.assertEqual(run.returncode, 2)
                self.assertIn("factory_tax_inclusive_price", run.stderr)
                self.assertFalse(self.output.exists())

    def test_batch_separate_groups_even_with_same_companies(self):
        second = deepcopy(self.product)
        second.update(quantity="60.00", factory_price=85, quotes=second["quotes"][:6])
        self.build(self.product, second)
        self.assertEqual([s["conclusion"] for s in self.summaries], ["中等偏优（可聊可压价）", "王牌底价优势"])
        self.assertEqual([s["metrics"]["median"] for s in self.summaries], ["115", "87.5"])
        self.assertIn("王牌底价优势", self.home.values())
        self.assertEqual(self.contacts["A29"], "Q027")
        self.assertEqual(self.details["A34"], "P032")
        self.assertEqual(self.home["C22"], "60 片")
        self.assertIn("想采购 60 片", self.home["B37"])
        for sheet in (self.contacts, self.details):
            self.assertTrue(sheet["D1"].endswith(" 先按最后一列「产品与采购量」筛选再对比。"))
        for sheet, column in [(self.contacts, "R"), (self.details, "U"), (self.visits, "G")]:
            self.assertEqual(sheet[column + "2"], "产品与采购量")
            groups = {v for k, v in sheet.items() if k.startswith(column) and k != column + "2"}
            self.assertEqual(groups, {s["product"] for s in self.summaries})
            self.assertTrue(any(" · 60 片 · " in group for group in groups))

    def test_more_than_a_hundred_supplied_records_and_untrusted_text(self):
        template = self.product["quotes"][0]
        self.product.update(factory_price="100", visits=[])
        self.product["quotes"] = [
            dict(template, supplier=f"虚构星栅厂{i}", supplier_id=f"s{i}", price=str(i),
                 url=f"https://store.example/item?id={i}&skuId=2", notes="=虚构文字")
            for i in range(150, 49, -1)]
        self.build()
        self.assertIn("比我方便宜 50 家 ｜ 与我方持平 1 家 ｜ 比我方贵 50 家", self.home["A11"])
        self.assertEqual(self.home["E6"], "100")
        self.assertIn("跟市场中间价持平", self.home["A12"])
        self.assertEqual(self.scope[0][1], "101")
        self.assertEqual(self.contacts["A103"], "Q101")
        self.assertEqual(self.details["N103"], "=虚构文字")

    def test_other_material_same_business_and_tracking_variants(self):
        first, second = self.product["quotes"][:2]
        cheaper = dict(first, price="80.20", url=first["url"] + "?skuId=x&spm=abc#part")
        alternative = dict(first, category="异材质低价替代", price=1)
        own = dict(second, supplier=self.product["factory_name"], price=1)
        self.product.update(quotes=[first, alternative, own, cheaper, second], visits=[])
        self.build()
        self.assertEqual(self.scope[0][1], "2")
        self.assertEqual(self.home["D6"], "2")
        self.assertEqual(self.contacts["G3"], "80.20")
        self.assertEqual(self.contacts["I3"], "-0.198")
        self.assertEqual(self.details["C3"], "比我方便宜")
        self.assertEqual(self.details["C6"], "异材质替代")
        self.assertIn("2 家公司 / 4 条报价", self.home["A11"])

    def test_invalid_input_is_not_published(self):
        for bad in [dict(price="NaN"), dict(price=0), dict(category="区间或门槛待核"),
                    dict(source="列表页线索"), dict(url="file:invalid"), dict(evidence_url="javascript:void(0)"),
                    dict(notes="第一行\r\n第二行\x0b")]:
            with self.subTest(bad=bad):
                product = deepcopy(self.product)
                product["quotes"][0].update(bad)
                run = self.run_builder(product)
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertNotIn("Traceback", run.stderr)
                self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
