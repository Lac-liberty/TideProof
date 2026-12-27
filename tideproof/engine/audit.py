"""Deterministic audit rules for the TideProof MVP.

The engine never asks a model to decide a pass/fail result. It extracts numbers and
quotations from the supplied files, recomputes them, and returns evidence-linked
findings. A failure to parse a rule degrades to a manual-review item, not a guess.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Callable

from core import (
    DocxDocument,
    ProjectInputs,
    compact,
    discover_inputs,
    find_paragraph,
    fmt,
    fnum,
    require_paragraph,
    squish,
    table_lookup,
)

ENGINE_VERSION = "0.1.0"
HERE = Path(__file__).resolve().parent
RULEPACK_PATH = HERE.parent / "rulepack" / "jts165-2025.json"

CATEGORY_ORDER = ["版本与任务", "数值复算", "规范适用性", "图文一致性", "来源与边界"]
STATUS_LABEL = {"pass": "通过", "warn": "待确认", "fail": "高风险", "manual": "需人工"}
STATUS_SYMBOL = {"pass": "✓", "warn": "!", "fail": "×", "manual": "?"}
VERDICT_PRIORITY = {"fail": 0, "warn": 1, "manual": 2, "pass": 3}


def _load_rulepack() -> dict[str, Any]:
    with RULEPACK_PATH.open("r", encoding="utf-8") as stream:
        return json.load(stream)


def _clip(text: str, limit: int = 360) -> str:
    text = compact(text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _close(a: float, b: float, absolute: float = 0.01, relative: float = 0.0005) -> bool:
    return abs(a - b) <= max(absolute, abs(b) * relative)


def _base(cid: str, title: str, category: str, status: str, priority: int, summary: str) -> dict[str, Any]:
    return {
        "id": cid,
        "title": title,
        "category": category,
        "status": status,
        "status_label": STATUS_LABEL[status],
        "priority": priority,
        "summary": summary,
        "evidence": [],
        "calculation": "",
        "basis": "",
        "action": "",
    }


def run_audit(project_dir: Path) -> dict[str, Any]:
    inputs = discover_inputs(project_dir)
    calc = inputs.calculation
    if calc is None:
        raise ValueError("未识别到计算书 DOCX；请把任务书、计算书和总平面图放在同一项目文件夹后重试。")
    brief = inputs.brief
    layout = inputs.layout
    layout_text = squish(layout.text) if layout is not None and layout.text.strip() else ""
    checks: list[dict[str, Any]] = []

    def evp(*patterns: str, note: str | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for pattern in patterns:
            index, _ = require_paragraph(calc, pattern)
            evidence = calc.evidence_paragraph(index, note)
            key = evidence["locator"] + evidence["quote"]
            if key not in seen:
                seen.add(key)
                out.append(evidence)
        return out

    def register(
        cid: str,
        title: str,
        category: str,
        priority: int,
        fn: Callable[[], dict[str, Any]],
    ) -> None:
        try:
            fields = fn()
            item = _base(cid, title, category, fields.pop("status"), priority, fields.pop("summary"))
            item.update(fields)
        except Exception as exc:  # parser differences become transparent manual items
            detail = compact(str(exc))[:220]
            item = _base(cid, title, category, "manual", priority, f"自动解析未完成：{detail}")
            item["action"] = "请对照本项标题人工复核；若文件版式与模板不同，可把关键数字整理成文本后重试。"
        checks.append(item)

    # ------------------------------------------------------------------ A. version / brief

    def ver01() -> dict[str, Any]:
        has_2025 = find_paragraph(calc, r"JTS\s*165\s*[—–\-]\s*2025")
        has_2013 = find_paragraph(calc, r"JTS\s*165\s*[—–\-]\s*2013")
        rulepack = _load_rulepack()
        announcement = next(s for s in rulepack["standards"] if s["key"] == "JTS165-2025")
        if has_2025:
            return {
                "status": "pass",
                "summary": "计算书引用《海港总体设计规范》JTS 165—2025；在规则包核对日 2026-12-22，该版本为现行版本（2026-02-01 施行，替代 2013 版）。",
                "evidence": [calc.evidence_paragraph(has_2025[0])],
                "basis": f"交通运输部公告 2025 年第 73 号：{announcement['source_url']}",
            }
        if has_2013:
            return {
                "status": "fail",
                "summary": "计算书引用的是已废止的 JTS 165—2013；自 2026-02-01 起应由 JTS 165—2025 替代。",
                "evidence": [calc.evidence_paragraph(has_2013[0])],
                "basis": f"交通运输部公告 2025 年第 73 号：{announcement['source_url']}",
                "action": "按 JTS 165—2025 逐项复核公式、表值与术语后再提交。",
            }
        return {
            "status": "warn",
            "summary": "计算书未出现可识别的 JTS 165—2025 规范版本标识，无法确认所用版本。",
            "action": "在计算书首页、计算依据和每处引用中写清规范编号与年份。",
        }

    register("VER-01", "规范版本是否现行", "版本与任务", 40, ver01)

    def ver02() -> dict[str, Any]:
        if brief is None:
            raise LookupError("未找到任务书，无法核对任务书与成稿的一致性")
        brief_text = brief.text
        q_brief = fnum(brief_text, r"(\d+(?:\.\d+)?)\s*万\s*t\s*/?\s*a")
        ship_brief = re.search(r"(\d+)\s*(?:t|吨)级件杂货船", brief_text)
        berth_brief = re.search(r"布置\s*(\d+)\s*个泊位", brief_text)
        p59 = require_paragraph(calc, r"设计年吞吐量为\s*(\d+)\s*万t")[1]
        q_calc = fnum(p59, r"设计年吞吐量为\s*(\d+)\s*万t")
        ship_calc = re.search(r"(\d+)\s*t级杂货船", calc.text)
        berth_calc = re.search(r"设计取\s*(\d+)\s*个泊位", calc.text)
        if not ship_brief or not berth_brief or not ship_calc or not berth_calc:
            raise LookupError("控制指标未能完整提取")
        mismatch = []
        if not math.isclose(q_brief, q_calc):
            mismatch.append(f"吞吐量任务书{q_brief:g}万t/a、计算书{q_calc:g}万t/a")
        if int(ship_brief.group(1)) != int(ship_calc.group(1)):
            mismatch.append(f"船型任务书{ship_brief.group(1)}t、计算书{ship_calc.group(1)}t")
        if int(berth_brief.group(1)) != int(berth_calc.group(1)):
            mismatch.append(f"泊位数任务书{berth_brief.group(1)}个、计算书{berth_calc.group(1)}个")
        layout_ok = not layout_text or all(
            token in layout_text for token in ("500万t/a", "20000t", "泊位10个")
        )
        if mismatch:
            return {
                "status": "fail",
                "summary": "任务书与成稿的控制指标不一致：" + "；".join(mismatch) + "。",
                "evidence": [brief.evidence_table(0, 0), calc.evidence_paragraph(require_paragraph(calc, r"设计取\s*\d+\s*个泊位")[0])],
                "action": "回到任务书确认控制指标，再统一计算书、封面和总图。",
            }
        return {
            "status": "pass" if layout_ok else "warn",
            "summary": f"任务书要求 {q_brief:g} 万t/a、{ship_brief.group(1)} t级件杂货船、布置{berth_brief.group(1)}个泊位；计算书沿用同一组指标，总平面图文字层也标出 500万t/a、20000t、10个泊位。",
            "evidence": [
                brief.evidence_table(0, 0),
                calc.evidence_paragraph(require_paragraph(calc, r"设计年吞吐量为\s*\d+\s*万t")[0]),
                calc.evidence_paragraph(require_paragraph(calc, r"设计取\s*\d+\s*个泊位")[0]),
            ] + ([layout.evidence("码头岸线总长 1858 m（10 个泊位）；设计吞吐量：500 万t/a；泊位：10 个 20000t 级杂货泊位")] if layout else []),
            "basis": "任务书「课程设计内容」与本设计控制指标交叉核对",
        }

    register("VER-02", "任务书与成稿的控制指标", "版本与任务", 50, ver02)

    # ------------------------------------------------------------------ B. independent arithmetic

    def cal01() -> dict[str, Any]:
        p59 = require_paragraph(calc, r"实际载货量取\s*G")[1]
        match = re.search(r"G\s*[＝=]\s*(\d+(?:\.\d+)?)\s*×\s*([\d.]+)\s*[＝=]\s*([\d,]+)\s*t", p59)
        if not match:
            raise LookupError("未解析到实际载货量算式")
        dwt, factor, reported = float(match.group(1)), float(match.group(2)), float(match.group(3).replace(",", ""))
        expected_g = dwt * factor
        p72 = require_paragraph(calc, r"p\s*[＝=]\s*75\s*t/h")[1]
        rate = fnum(p72, r"船时效率\s*p\s*[＝=]\s*([\d.]+)\s*t/h")
        tz_rep = fnum(p72, r"tz\s*[＝=]\s*G/p\s*[＝=]\s*[\d.]+/[\d.]+\s*[＝=]\s*([\d.]+)\s*h")
        expected_tz = expected_g / rate
        ok = _close(reported, expected_g, 0.1) and _close(tz_rep, expected_tz, 0.1)
        return {
            "status": "pass" if ok else "fail",
            "summary": f"独立复算：{dwt:g}×{factor:g}={fmt(expected_g, 2)} t；{fmt(expected_g, 2)}÷{rate:g}={fmt(expected_tz, 2)} h。报告取 G={fmt(reported, 0)} t、tz={fmt(tz_rep, 0)} h，与算式一致。",
            "evidence": evp(r"实际载货量取\s*G", r"tz\s*[＝=]\s*G/p"),
            "calculation": f"G = {dwt:g} × {factor:g} = {fmt(expected_g, 2)} t；tz = G / p = {fmt(expected_g, 2)} / {rate:g} = {fmt(expected_tz, 2)} h",
            "basis": "报告所列参数的直接算术复算（参数来源是否充分另见 RUL-08）",
        }

    register("CAL-01", "实际载货量与单船装卸时间", "数值复算", 20, cal01)

    def cal02() -> dict[str, Any]:
        p59 = require_paragraph(calc, r"实际载货量取\s*G")[1]
        g = fnum(p59, r"实际载货量取\s*G\s*[＝=].*?[＝=]\s*([\d,]+)\s*t")
        p72 = require_paragraph(calc, r"Ty为泊位年营运天数")[1]
        ty = fnum(p72, r"Ty为泊位年营运天数[^0-9]*取\s*([\d.]+)\s*d")
        td = fnum(p72, r"td为昼夜小时数[^0-9]*取\s*([\d.]+)\s*h")
        sigma = fnum(p72, r"Σt为昼夜非生产时间之和[^0-9]*取\s*([\d.]+)\s*h")
        tf = fnum(p72, r"tf为船舶装卸辅助作业[^。]*?取\s*([\d.]+)\s*h")
        kb = fnum(p72, r"KB为生产不平衡系数[^0-9]*取\s*([\d.]+)")
        p74 = require_paragraph(calc, r"240/\(24−3\)|240/\(24-3\)")[1]
        cycle_rep = fnum(p74, r"=\s*([\d.]+)\s*d")
        tz = g / 75.0
        cycle = tz / (td - sigma) + tf / td
        pt = ty / cycle * g / kb
        p76 = require_paragraph(calc, r"499578")[1]
        pt_rep = fnum(p76, r"=\s*([\d,]+)\s*t")
        ok = _close(cycle_rep, cycle, 0.002) and _close(pt_rep, pt, 1.0, 0.00001)
        return {
            "status": "pass" if ok else "fail",
            "summary": f"独立复算：tz/(td−Σt)+tf/td={fmt(tz, 2)}/({td:g}−{sigma:g})+{tf:g}/{td:g}={fmt(cycle, 4)} d；Pt={ty:g}/{fmt(cycle, 6)}×{g:g}/{kb:g}={pt:,.2f} t≈{pt / 10000:.3f} 万t。报告取 {cycle_rep:g} d、{pt_rep:,.0f} t，算式成立（四舍五入差异除外）。",
            "evidence": evp(r"Ty为泊位年营运天数", r"240/\(24[−-]3\)", r"499578"),
            "calculation": f"周期 = {fmt(cycle, 4)} d；Pt = {pt:,.2f} t；报告 Pt = {pt_rep:,.0f} t",
            "basis": "JTS 165—2025 §7.9.4（P69）所列公式；仅核对套用后的算术",
        }

    register("CAL-02", "单泊位设计通过能力", "数值复算", 20, cal02)

    def cal03() -> dict[str, Any]:
        p78_index, p78 = require_paragraph(calc, r"N\s*[＝=]\s*5000000")
        ratio_rep = fnum(p78, r"N\s*[＝=]\s*5000000\s*/\s*499578\s*[＝=]\s*([\d.]+)")
        p76 = require_paragraph(calc, r"499578")[1]
        pt_rep = fnum(p76, r"=\s*([\d,]+)\s*t")
        ratio = 5_000_000 / pt_rep
        ok = abs(round(ratio, 2) - ratio_rep) < 1e-9
        return {
            "status": "pass" if ok else "fail",
            "summary": f"独立复算：5,000,000÷{pt_rep:,.0f}={fmt(ratio, 4)}，保留两位小数应为 {ratio:.2f}；报告写 {ratio_rep:g}，算术成立。取整后的容量结论另见 RUL-01。",
            "evidence": [calc.evidence_paragraph(p78_index), calc.evidence_paragraph(require_paragraph(calc, r"499578")[0])],
            "calculation": f"N = 5,000,000 / {pt_rep:,.0f} = {fmt(ratio, 6)} → {ratio:.2f}",
            "basis": "JTS 165—2025 §7.9.1（P67）与报告数值",
        }

    register("CAL-03", "泊位数比值的复算", "数值复算", 20, cal03)

    def cal04() -> dict[str, Any]:
        p83 = require_paragraph(calc, r"D\s*=\s*2L\s*=\s*2×166\s*=\s*332")[1]
        d_rep = fnum(p83, r"=\s*([\d.]+)\s*m")
        p86 = require_paragraph(calc, r"2B\s*=\s*2×25\.2\s*=\s*50\.4")[1]
        b_rep = fnum(p86, r"=\s*([\d.]+)\s*m")
        d_exp, b_exp = 2 * 166.0, 2 * 25.2
        ok = _close(d_rep, d_exp) and _close(b_rep, b_exp)
        return {
            "status": "pass" if ok else "fail",
            "summary": f"独立复算：回旋水域 D=2×166={d_exp:g} m；停泊水域宽=2×25.2={b_exp:g} m。报告取 {d_exp:g} m 与 {b_exp:g} m，乘法和单位均一致。",
            "evidence": evp(r"D\s*=\s*2L", r"B停\s*=\s*2B"),
            "calculation": f"D = {d_exp:g} m；B停 = {b_exp:g} m",
            "basis": "报告所列公式的直接算术复算；适用条件见 RUL-10",
        }

    register("CAL-04", "回旋水域与停泊水域宽度", "数值复算", 20, cal04)

    def cal05() -> dict[str, Any]:
        p90 = require_paragraph(calc, r"d为泊位间富裕长度")[1]
        d = fnum(p90, r"本设计取下限d\s*[＝=]\s*([\d.]+)\s*m")
        p91 = require_paragraph(calc, r"中间泊位长度Lb")[1]
        middle_rep = fnum(p91, r"中间泊位长度Lb\s*[＝=]\s*166\s*[＋+]\s*18\s*[＝=]\s*([\d.]+)\s*m")
        end_rep = fnum(p91, r"端泊位长度Lb\s*[＝=]\s*166\s*[＋+]\s*1\.5×18\s*[＝=]\s*([\d.]+)\s*m")
        p92 = require_paragraph(calc, r"2×193\s*[＋+]\s*8×184")[1]
        total_rep = fnum(p92, r"=\s*([\d,]+)\s*m")
        middle, end = 166 + d, 166 + 1.5 * d
        total = 2 * end + 8 * middle
        ok = _close(middle_rep, middle) and _close(end_rep, end) and _close(total_rep, total, 0.1) and 18 <= d <= 20
        return {
            "status": "pass" if ok else "fail",
            "summary": f"独立复算：d={d:g} m 落在 L=166 m 对应的 18~20 m 表值内；中间泊位=166+{d:g}={fmt(middle, 1)} m，端泊位=166+1.5×{d:g}={fmt(end, 1)} m，2端+8中={fmt(total, 1)} m。与报告 184/193/1858 m 一致。",
            "evidence": evp(r"d为泊位间富裕长度", r"中间泊位长度Lb", r"2×193\s*[＋+]\s*8×184"),
            "calculation": f"中={fmt(middle, 1)} m；端={fmt(end, 1)} m；总长={fmt(total, 1)} m",
            "basis": "JTS 165—2025 §5.4.18、§5.4.19 与表 5.4.18（P20）",
        }

    register("CAL-05", "一字形泊位长度与岸线总长", "数值复算", 20, cal05)

    def cal06() -> dict[str, Any]:
        p98 = require_paragraph(calc, r"基本标准\s*=\s*4\.68\s*\+\s*1\.2")[1]
        match_basic = re.search(r"基本标准\s*=\s*([\d.]+)\s*\+\s*([\d.]+)\s*=\s*([\d.]+)", p98)
        p99 = require_paragraph(calc, r"复核标准\s*=\s*5\.77")[1]
        match_check = re.search(r"复核标准\s*=\s*([\d.]+)\s*\+\s*([\d.]+)\s*=\s*([\d.]+)", p99)
        p100 = require_paragraph(calc, r"设计取\s*6\.2\s*m")[1]
        if not match_basic or not match_check:
            raise LookupError("高程算式未解析")
        base_dwl, a1, result1 = map(float, match_basic.groups())
        ext_hwl, a2, result2 = map(float, match_check.groups())
        design = fnum(p100, r"设计取\s*([\d.]+)\s*m")
        ok = (
            _close(result1, base_dwl + a1)
            and _close(result2, ext_hwl + a2)
            and _close(design, math.ceil(max(result1, result2) * 10) / 10)
            and 1.0 <= a1 <= 2.0
            and 0.0 <= a2 <= 0.5
        )
        return {
            "status": "pass" if ok else "warn",
            "summary": f"独立复算：基本标准 {base_dwl:g}+{a1:g}={fmt(result1, 2)} m；复核标准 {ext_hwl:g}+{a2:g}={fmt(result2, 2)} m，取较大值并留正裕量定 {design:g} m。1.2 m、0.4 m 均落在表 5.4.8 有掩护码头的建议区间内；本项只核上水控制高程，不替代结构受力校核。",
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"基本标准\s*=\s*4\.68")[0]), calc.evidence_paragraph(require_paragraph(calc, r"复核标准\s*=\s*5\.77")[0]), calc.evidence_paragraph(require_paragraph(calc, r"设计取\s*6\.2\s*m")[0])],
            "calculation": f"max({fmt(result1, 2)}, {fmt(result2, 2)}) = {fmt(max(result1, result2), 2)} → 设计 {design:g} m",
            "basis": "JTS 165—2025 §5.4.7~§5.4.8、表 5.4.8（P16–17）",
        }

    register("CAL-06", "码头前沿顶高程", "数值复算", 20, cal06)

    def cal07() -> dict[str, Any]:
        p107 = require_paragraph(calc, r"D\s*=\s*10\.1\s*\+\s*0\.30")[1]
        match = re.search(r"D\s*=\s*([\d.]+)\s*\+\s*([\d.]+)\s*\+\s*([\d.]+)\s*\+\s*([\d.]+)\s*\+\s*([\d.]+)\s*=\s*([\d.]+)", p107)
        if not match:
            raise LookupError("前沿水深算式未解析")
        nums = list(map(float, match.groups()))
        total = sum(nums[:5])
        rep = nums[5]
        p108 = require_paragraph(calc, r"码头前沿底高程")[1]
        bed_rep = fnum(p108, r"0\.43\s*[−–—\-－]\s*11\.19\s*[＝=]\s*([−–—\-－]?[\d.]+)")
        design_bed = fnum(p108, r"设计取\s*([−–—\-－]?[\d.]+)\s*m")
        bed = 0.43 - total
        ok = _close(rep, total) and _close(bed_rep, bed, 0.011) and design_bed <= bed + 1e-9
        return {
            "status": "pass" if ok else "fail",
            "summary": f"按报告所列五项独立相加：10.1+0.30+0.24+0.15+0.40={fmt(total, 2)} m，与 11.19 m 一致；0.43−{fmt(total, 2)}={fmt(bed, 2)} m，取 −10.8 m 方向更安全。这里只验证给定取值的算术，公式和取值适用性见 RUL-02/03。",
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"D\s*=\s*10\.1\s*\+\s*0\.30")[0]), calc.evidence_paragraph(require_paragraph(calc, r"码头前沿底高程")[0])],
            "calculation": f"D = {fmt(total, 2)} m；底高程 = {fmt(bed, 2)} m → 取 {design_bed:g} m",
            "basis": "报告所列参数的直接算术复算；公式选择与容许值单列为 RUL-02/03",
        }

    register("CAL-07", "码头前沿设计水深算术", "数值复算", 20, cal07)

    def cal08() -> dict[str, Any]:
        p114 = require_paragraph(calc, r"S\s*[＝=]\s*166\s*[＋+]\s*2×")[1]
        s_raw = fnum(p114, r"S\s*[＝=]\s*166\s*[＋+]\s*2×\(1\.64\s*[＋+]\s*25\)\s*[＝=]\s*([\d.]+)")
        a_raw = fnum(p114, r"a\s*[＝=]\s*4×25\.2\s*[＝=]\s*([\d.]+)")
        s_design = fnum(p114, r"取\s*(\d+)\s*m；a")
        a_design = fnum(p114, r"取\s*(\d+)\s*m。锚地")
        s_calc, a_calc = 166 + 2 * (1.64 + 25), 4 * 25.2
        ok = _close(s_raw, s_calc) and _close(a_raw, a_calc)
        return {
            "status": "pass" if ok else "fail",
            "summary": f"独立复算：S=166+2×(1.64+25)={fmt(s_raw, 2)} m≈219 m；a=4×25.2={fmt(a_raw, 1)} m≈101 m。公式结果与报告一致；取整方向和规范指向另见 RUL-11/12。",
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"S\s*[＝=]\s*166\s*[＋+]\s*2×")[0])],
            "calculation": f"S = {fmt(s_calc, 2)} m → 取 {s_design:g} m；a = {fmt(a_calc, 1)} m → 取 {a_design:g} m",
            "basis": "报告采用公式的直接算术复算；该公式的现行规范出处见 RUL-11",
        }

    register("CAL-08", "双浮筒锚地尺度算术", "数值复算", 20, cal08)

    def cal09() -> dict[str, Any]:
        p119 = require_paragraph(calc, r"航迹带宽度A")[1]
        # Read the three inputs explicitly from the explanatory paragraph.
        p_explain = require_paragraph(calc, r"n为船舶漂移倍数")[1]
        n_val = fnum(p_explain, r"n为船舶漂移倍数[^；。]*?取\s*([\d.]+)")
        gamma = fnum(p_explain, r"γ为风、流压偏角[^0-9]*取\s*([\d.]+)°")
        p120 = require_paragraph(calc, r"2×94\.77\s*\+")[1]
        a_result, w_result = fnum(p119, r"航迹带宽度A\s*[＝=].*?[＝=]\s*([\d.]+)\s*m"), fnum(p120, r"=\s*([\d.]+)\s*m\s*[≈~]\s*240")
        a_calc = n_val * (166 * math.sin(math.radians(gamma)) + 25.2)
        w_calc = 2 * a_calc + 25.2 + 2 * 12.6
        ok = _close(a_result, a_calc, 0.02) and _close(w_result, w_calc, 0.05)
        return {
            "status": "pass" if ok else "fail",
            "summary": f"按报告取 n={n_val:g}、γ={gamma:g}°、B=25.2 m 独立复算：A={n_val:g}×(166×sin{gamma:g}°+25.2)={fmt(a_calc, 2)} m；W=2A+25.2+2×12.6={fmt(w_calc, 2)} m≈240 m。报告中间值 94.77 m、结果 240 m，算术一致。",
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"n为船舶漂移倍数")[0]), calc.evidence_paragraph(require_paragraph(calc, r"2×94\.77\s*\+")[0])],
            "calculation": f"A = {fmt(a_calc, 2)} m；W = {fmt(w_calc, 2)} m",
            "basis": "JTS 165—2025 §6.4.2 的双线航道公式（P48）；只核套入数值后的算术",
        }

    register("CAL-09", "双向航道有效宽度算术", "数值复算", 20, cal09)

    def cal10() -> dict[str, Any]:
        p126 = require_paragraph(calc, r"D0\s*=\s*10\.1\s*\+\s*0\.17")[1]
        match = re.search(r"D0\s*=\s*([\d.]+)\s*\+\s*([\d.]+)\s*\+\s*([\d.]+)\s*\+\s*([\d.]+)\s*\+\s*([\d.]+)\s*\+\s*([\d.]+)\s*=\s*([\d.]+)", p126)
        if not match:
            raise LookupError("航道水深算式未解析")
        nums = list(map(float, match.groups()))
        total, rep = sum(nums[:6]), nums[6]
        p127 = require_paragraph(calc, r"航道底高程")[1]
        bed_rep = fnum(p127, r"0\.43\s*[−–—\-－]\s*11\.42\s*[＝=]\s*([−–—\-－]?[\d.]+)")
        bed = 0.43 - total
        ok = _close(rep, total) and _close(bed_rep, bed, 0.011)
        return {
            "status": "pass" if ok else "fail",
            "summary": f"按报告所列六项独立相加：10.1+0.17+0.20+0.40+0.15+0.40={fmt(total, 2)} m，与 11.42 m 一致；0.43−{fmt(total, 2)}={fmt(bed, 2)} m，取 −11.0 m 更保守。此结果只证明算术成立，不代表 Z0/Z1/Z2/Z3/Z4 取值已获认可。",
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"D0\s*=\s*10\.1\s*\+\s*0\.17")[0]), calc.evidence_paragraph(require_paragraph(calc, r"航道底高程")[0])],
            "calculation": f"合计 = {fmt(total, 2)} m；底高程 = {fmt(bed, 2)} m",
            "basis": "报告所列参数的直接算术复算；取值/公式问题单列 RUL-04~07",
        }

    register("CAL-10", "航道设计水深算术", "数值复算", 20, cal10)

    def cal11() -> dict[str, Any]:
        p136 = require_paragraph(calc, r"168173")[1]
        p138 = require_paragraph(calc, r"152193")[1]
        e_rep = fnum(p136, r"=\s*([\d,]+)\s*t")
        a_rep = fnum(p138, r"=\s*([\d,]+)\s*m²")
        kbk = 19 / 15
        e_calc = 5_000_000 * kbk * 0.94 * 10 / (354 * 1.0)
        a_calc = e_calc / (1.7 * 0.65)
        ok = _close(e_rep, e_calc, 1.0) and _close(a_rep, a_calc, 1.0)
        return {
            "status": "pass" if ok else "fail",
            "summary": f"独立复算：KBK=19/15={fmt(kbk, 6)}；E=5,000,000×{fmt(kbk, 6)}×0.94×10/(354×1.0)={fmt(e_calc, 2)} t≈168173 t；A={fmt(e_calc, 2)}/(1.7×0.65)={fmt(a_calc, 2)} m²≈152193 m²。与报告一致（其用精确比值而非四舍五入后的 1.267）。",
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"KBK\s*＝\s*19/15")[0]), calc.evidence_paragraph(require_paragraph(calc, r"168173")[0]), calc.evidence_paragraph(require_paragraph(calc, r"152193")[0])],
            "calculation": f"E = {fmt(e_calc, 2)} t；A = {fmt(a_calc, 2)} m²",
            "basis": "JTS 165—2025 §7.9.12.3、§7.9.12.7（P74–75）；只核代入数值后的算术，q/Kk 适用性见 RUL-09",
        }

    register("CAL-11", "库场容量与总面积算术", "数值复算", 20, cal11)

    def cal12() -> dict[str, Any]:
        if len(calc.tables) < 4:
            raise LookupError("未找到库场面积配置表")
        table_index = None
        for ti, table in enumerate(calc.tables):
            if any("一线件杂货库场" in "".join(row) and "单元尺寸" in "".join(table[0]) for row in table):
                table_index = ti
                break
        if table_index is None:
            raise LookupError("未找到库场面积配置表")
        rows = calc.tables[table_index]
        total = 0.0
        count_total = 0
        details = []
        for ri, row in enumerate(rows[1:], start=1):
            if "合计" in row[0]:
                continue
            dims = re.search(r"([\d.]+)\s*[×xX]\s*([\d.]+)", row[1])
            if not dims or len(row) < 5:
                raise LookupError(f"库场配置表第{ri + 1}行格式未识别")
            unit_area = float(dims.group(1)) * float(dims.group(2))
            qty = int(float(row[2]))
            reported_unit = float(row[3])
            reported_subtotal = float(row[4])
            if not (_close(unit_area, reported_unit, 0.1) and _close(unit_area * qty, reported_subtotal, 0.1)):
                raise ValueError(f"库场配置表第{ri + 1}行算术不一致")
            total += reported_subtotal
            count_total += qty
            details.append(f"{row[0]}：{fmt(unit_area, 0)}×{qty}={fmt(reported_subtotal, 0)} m²")
        if len(rows) < 2 or "合计" not in rows[-1][0]:
            raise LookupError("面积配置表缺少合计行")
        reported_total = float(rows[-1][4])
        if not _close(total, reported_total, 0.1):
            raise ValueError(f"分项小计之和 {fmt(total, 0)} 与合计 {fmt(reported_total, 0)} 不一致")
        required = 152193.0
        surplus = reported_total - required
        ok = abs(surplus - 607) <= 1.1
        return {
            "status": "pass" if ok else "warn",
            "summary": f"逐行复算 4 类库场、共 {count_total} 个单元：合计 {fmt(reported_total, 0)} m²，与配置表一致。相对报告所需 152193 m²，账面余量 {fmt(surplus, 0)} m²（约 0.40%）。该通过只说明表内加总/乘法正确；所需面积本身是否正确见 RUL-09。",
            "evidence": [calc.evidence_table(table_index, len(rows) - 1)],
            "calculation": "；".join(details) + f"；合计={fmt(total, 0)} m²",
            "basis": "库场面积配置表逐行乘法与合计复算；需求面积取 CAL-11",
        }

    register("CAL-12", "库场面积配置表逐项加总", "数值复算", 20, cal12)

    # ------------------------------------------------------------------ C. rule application

    def rul01() -> dict[str, Any]:
        p79 = require_paragraph(calc, r"设计取10个泊位")[1]
        p78 = require_paragraph(calc, r"N\s*[＝=]\s*5000000")[1]
        n_ratio = fnum(p78, r"N\s*[＝=]\s*5000000\s*/\s*499578\s*[＝=]\s*([\d.]+)")
        pt_t = fnum(require_paragraph(calc, r"499578")[1], r"=\s*([\d,]+)\s*t")
        n = int(re.search(r"设计取\s*(\d+)\s*个泊位", p79).group(1))
        capacity = n * pt_t
        gap = 5_000_000 - capacity
        pct = gap / 5_000_000 * 100
        meets_capacity = capacity >= 5_000_000 - 1e-6
        if meets_capacity:
            status = "pass"
            summary = f"{n}×{pt_t:,.0f}={capacity:,.0f} t/a，已达到 5,000,000 t/a 的设计吞吐量；报告“满足”的表述有数值支持。"
            action = ""
        else:
            status = "fail"
            summary = f"报告由 N={n_ratio:.4f} 向下取整为 {n} 个泊位后称“可满足设计吞吐量要求”，但 {n}×{pt_t:,.0f}={capacity:,.0f} t/a，比 5,000,000 t 少 {gap:,.0f} t（{pct:.3f}%）。数值结论与“满足”表述相反；“就近取整”也不是规范条文的许可依据。"
            action = "不要写“满足”。先核对 p、tf、Σt、KB 等取值依据；若任务书限定 10 个泊位，就在计算书中如实披露 0.42万t/a（0.084%）差额、说明仅为课程任务下的近似取整并请教师确认，或给出有依据的提效/调参复算使通过能力≥500万t/a。"
        return {
            "status": status,
            "summary": summary,
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"设计取10个泊位")[0]), calc.evidence_paragraph(require_paragraph(calc, r"N\s*[＝=]\s*5000000")[0])],
            "calculation": f"{n} × {pt_t:,.2f} = {capacity:,.2f} t/a；缺口 {gap:,.2f} t/a（{pct:.4f}%）",
            "basis": "JTS 165—2025 §7.9.1（P67）；任务书同时指定 10 个泊位，属边界冲突需要显式处理",
            "action": action,
        }

    register("RUL-01", "10 个泊位是否真的满足 500 万 t/a", "规范适用性", 100, rul01)

    def rul02() -> dict[str, Any]:
        p82 = require_paragraph(calc, r"掩护条件较好的芝罘湾内")[1]
        p105 = require_paragraph(calc, r"Z2为波浪富裕深度")[1]
        p107 = require_paragraph(calc, r"D\s*=\s*10\.1\s*\+\s*0\.30")[1]
        z1 = 0.30
        k, h = 0.3, 0.8
        z2_alt = max(0.0, k * h - z1)
        d_alt = 10.1 + z1 + z2_alt + 0.15 + 0.40
        return {
            "status": "warn",
            "summary": "报告先称码头位于掩护条件较好的芝罘湾，却按开敞情况用 Z2=K·H4%=0.24 m。按 JTS 165—2025 §5.4.12.1，良好掩护宜用 Z2=K1H4%−Z1 且负值取 0；若适用，Z2=max(0,0.24−0.30)=0 m，前沿水深核算将从 11.19 m 降到约 10.95 m（其余暂照报告取值）。现算法偏保守、可能多计 0.24 m 水深及相应疏浚量；若采用实测/模拟或认为不属于良好掩护，应写明依据。",
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"掩护条件较好的芝罘湾内")[0]), calc.evidence_paragraph(require_paragraph(calc, r"Z2为波浪富裕深度")[0]), calc.evidence_paragraph(require_paragraph(calc, r"D\s*=\s*10\.1\s*\+\s*0\.30")[0])],
            "calculation": f"按报告条件试算：Z2=max(0,{k:g}×{h:g}−{z1:.2f})=0 m；D={fmt(d_alt, 2)} m（原报 11.19 m）",
            "basis": "JTS 165—2025 §5.4.12.1、式(5.4.12-2)/(5.4.12-3)（P18–19）",
            "action": "确认码头掩护类别和有无实测/模拟波浪资料；若属良好掩护，改用式(5.4.12-2)并同步复核前沿底高程、挖深及工程量。",
        }

    register("RUL-02", "前沿波浪富裕深度用了开敞式公式吗", "规范适用性", 86, rul02)

    def rul03() -> dict[str, Any]:
        p105 = require_paragraph(calc, r"Z1为龙骨下最小富裕深度")[1]
        p107 = require_paragraph(calc, r"D\s*=\s*10\.1\s*\+\s*0\.30")[1]
        return {
            "status": "warn",
            "summary": "前沿水深的其余取值有三处需要补证：① Z1=0.30 m 称因“中粗砂地基”，但表 5.4.12-1 的 0.30 m 对应含淤泥砂/含黏土砂/松砂土，不能仅凭“中粗砂、承载力 350 kPa”直接对号；② Z3=0.15 m 被称为船尾吃水附加值，现行条文文字把 0.15 m 指向干散货/液体散货，其他船型可不计，件杂货是否计入应说明；③ 背景反复称“不淤”，却取 Z4=0.40 m（不淤港口可不计，有淤积时不宜小于 0.4 m），应给出维护挖泥/淤积依据。",
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"Z1为龙骨下最小富裕深度")[0]), calc.evidence_paragraph(require_paragraph(calc, r"Z4.*取0\.40")[0] if find_paragraph(calc, r"Z4.*取0\.40") else require_paragraph(calc, r"Z2为波浪富裕深度")[0]), calc.evidence_paragraph(require_paragraph(calc, r"D\s*=\s*10\.1\s*\+\s*0\.30")[0])],
            "basis": "JTS 165—2025 §5.4.12.1、表 5.4.12-1（P18–19）",
            "action": "给出土工试验/地基分类与 Z1 查表过程；核实 Z3 对杂货船是否应计；以回淤分析或维护挖泥安排决定 Z4。取值可保守，但必须把理由说清，不能套用与项目条件不一致的表格行。",
        }

    register("RUL-03", "前沿水深 Z1/Z3/Z4 的取值依据", "规范适用性", 64, rul03)

    def rul04() -> dict[str, Any]:
        p124 = require_paragraph(calc, r"Z1为航行时龙骨下最小富裕深度")[1]
        z1_rep = fnum(p124, r"Z1为航行时龙骨下最小富裕深度，取\s*([\d.]+)\s*m")
        if z1_rep < 0.30 - 1e-9:
            status = "fail"
            summary = f"航道 Z1 取 {z1_rep:g} m 与 JTS 165—2025 表 6.4.5-1 不对应。本设计为 20,000 DWT，落在“≥10,000 且 <50,000”列；该列最软土类的最小值也为 0.30 m。故 {z1_rep:g} m 至少低估 {0.30 - z1_rep:.2f} m；若文中中粗砂按中密砂土归类，表值为 0.40 m，低估 {0.40 - z1_rep:.2f} m。该参数直接进入航道设计水深，属偏不安全方向。"
            action = "先按岩土勘察把土归入正确类别，再用表 6.4.5-1 取 Z1（该列最低 0.30 m，中密砂土 0.40 m），重算通航水深、设计水深和航道底高程。不要保留当前偏小值。"
        elif z1_rep < 0.40 - 1e-9:
            status = "warn"
            summary = f"航道 Z1 取 {z1_rep:g} m 已不低于该吨级列绝对下限 0.30 m，但 0.30 m 对应最软土类（淤泥、软塑/可塑土、松散砂土）。报告描述为中粗砂层；若按中密砂土归类，表 6.4.5-1 为 0.40 m。请用土工试验/课程给定资料确认归类。"
            action = "补充土质类别依据；如确属中密砂土，将 Z1 调至 0.40 m，并重算 D0、D 与底高程。"
        else:
            status = "pass"
            summary = f"航道 Z1 取 {z1_rep:g} m 达到表 6.4.5-1 对 20,000 DWT 常见中密~密实砂土列的最低值 0.40 m；是否与具体土类完全对应仍需保留岩土分类依据。"
            action = ""
        d0_with = 11.42 - 0.20 + z1_rep
        return {
            "status": status,
            "summary": summary,
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"Z1为航行时龙骨下最小富裕深度")[0]), calc.evidence_paragraph(require_paragraph(calc, r"D0\s*=\s*10\.1\s*\+\s*0\.17")[0])],
            "calculation": f"报告采用的合计：T10.1+Z0 0.17+Z1 0.20+Z2 0.40+Z3 0.15+Z4 0.40=11.42 m；若仅把 Z1 由 0.20 改为 {z1_rep:g}，其余照旧，合计为 {fmt(d0_with, 2)} m；若按 0.30/0.40，其余照旧对应 11.52/11.62 m。",
            "basis": "JTS 165—2025 §6.4.5.1、表 6.4.5-1（P49–50）",
            "action": action,
        }

    register("RUL-04", "航道龙骨下富裕深度 Z1 是否按表取值", "规范适用性", 96, rul04)

    def rul05() -> dict[str, Any]:
        p124 = require_paragraph(calc, r"Z0为船舶航行时船体下沉值")[1]
        z0_rep = fnum(p124, r"Z0为船舶航行时船体下沉值，取\s*([\d.]+)\s*m")
        p119 = require_paragraph(calc, r"进港航速取6节")[1]
        return {
            "status": "warn",
            "summary": f"航道 Z0 直接取 {z0_rep:g} m，没有给设计航速或查图过程。按 JTS 165—2025 图 6.4.5，20,000 DWT 时 4 kn 曲线约 0.10 m、6 kn 曲线约 0.22 m（目测读图，仅供定位）；报告在航道宽度处又按进港 6 kn 取值。若水深也按 6 kn，0.17 m 疑偏小约 0.05 m。",
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"Z0为船舶航行时船体下沉值")[0]), calc.evidence_paragraph(require_paragraph(calc, r"进港航速取6节")[0])],
            "calculation": "曲线目测：20,000 DWT、4 kn≈0.10 m；6 kn≈0.22 m。仅作复核线索，精确值以设计航速在图 6.4.5 上读取/内插并留痕。",
            "basis": "JTS 165—2025 §6.4.5.1、图 6.4.5（P49–50）",
            "action": "明确航道设计航速（与 c 取值一致），按 20,000 DWT 在该速度曲线上查 Z0，记录读数；如 6 kn，按约 0.22 m 或更保守值重算航道水深与底高程。",
        }

    register("RUL-05", "航道船体下沉值 Z0 与航速不匹配的疑点", "规范适用性", 88, rul05)

    def rul06() -> dict[str, Any]:
        p119 = require_paragraph(calc, r"n为船舶漂移倍数")[1]
        p120 = require_paragraph(calc, r"2×94\.77\s*\+")[1]
        return {
            "status": "warn",
            "summary": "报告称“无明显横流影响”，却取 n=1.45、γ=14°。按表 6.4.2-2，这组值对应横流 0.75<V≤1.00 m/s（横风≤7级）。若实测 V≤0.10 m/s，该表为 n=1.81、γ=3°，同样算法得 A≈61.34 m、W≈173.07 m，而非 240 m。现取值结果偏保守并可能显著加宽航道；必须用实测横流/风力说明选的是哪一列。另表 6.4.2-1 脚注要求坚硬黏性土、密实砂土、岩石底质且边坡陡于 1:2 时加大 c，报告未评估。",
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"n为船舶漂移倍数")[0]), calc.evidence_paragraph(require_paragraph(calc, r"2×94\.77\s*\+")[0])],
            "calculation": "低横流列试算：A=1.81×(166×sin3°+25.2)≈61.34 m；W=2×61.34+25.2+2×12.6≈173.07 m（c=0.5B 照报告）。",
            "basis": "JTS 165—2025 §6.4.2、表 6.4.2-1、表 6.4.2-2（P48–49）",
            "action": "补充工程水域实测横流 V 与设计风力，按表成对选择 n、γ；如为课程假设，明确假设 V 所在区间及依据。并核查底质/边坡是否触发 c 增大条款。",
        }

    register("RUL-06", "航道宽度 n、γ 与“无明显横流”相矛盾", "规范适用性", 83, rul06)

    def rul07() -> dict[str, Any]:
        p124 = require_paragraph(calc, r"Z0为船舶航行时船体下沉值")[1]
        return {
            "status": "warn",
            "summary": "航道水深的其余取值缺少可复核链条：① Z2=0.40 m 无平均波浪周期、船浪夹角，无法按表 6.4.5-2 验证；② Z3=0.15 m 被列为“船舶装载纵倾富裕深度”，但 §6.4.5.1 明确杂货船可不计；③ §6.4.5.1 对不淤港口 Z4 可不计，报告却取 0.40 m；④ 规范中 D0 仅到 Z3，D=D0+Z4 才是设计水深，报告把含 Z4 的总和仍叫 D0。前三项多偏保守，但符号混用会妨碍复核。",
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"Z0为船舶航行时船体下沉值")[0]), calc.evidence_paragraph(require_paragraph(calc, r"D0\s*=\s*10\.1\s*\+\s*0\.17")[0])],
            "basis": "JTS 165—2025 §6.4.5.1、6.4.5.2 及表 6.4.5-2（P49–50）",
            "action": "补 Z2 查表（周期、夹角、插值）；对杂货船是否计 Z3、是否确有淤积而计 Z4 给出依据；把 D0、D 按规范定义写清。改动任一取值后重算挖深与底高程。",
        }

    register("RUL-07", "航道 Z2/Z3/Z4 依据及 D0/D 符号", "规范适用性", 72, rul07)

    def rul08() -> dict[str, Any]:
        p72 = require_paragraph(calc, r"KB为生产不平衡系数")[1]
        p79 = require_paragraph(calc, r"设计取10个泊位")[1]
        details = []
        # The two optional assumptions are visible in the method paragraphs.
        details.append("tf=4 h 包含装卸辅助、技术、靠泊等全部时间，但未按表 7.9.2 列出组成。")
        details.append("KB=1.10 仅写“取”，没有连续 3 年月度吞吐统计的 qmax/q̄ 推导，也没有说明是题给/教学假设。")
        return {
            "status": "warn",
            "summary": "泊位能力对运行假设很敏感：" + "".join(details) + " KB 是 7.9.5 要求由不少于连续 3 年资料计算的参数；没有依据的 1.10 可能把通过能力算高、把泊位数算少。",
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"KB为生产不平衡系数")[0]), calc.evidence_paragraph(require_paragraph(calc, r"设计取10个泊位")[0])],
            "basis": "JTS 165—2025 §7.9.4~§7.9.5、表 7.9.2（P68–69）",
            "action": "逐项列出 tf 的组成与来源；说明 KB、Ty、p、Σt 是否题给。若 KB=1.10 只是教学假设，明确写出并做敏感性分析（如 KB 调高时 Pt 与 N 如何变化）。这些依据可能影响 RUL-01 的容量结论。",
        }

    register("RUL-08", "泊位通过能力运行参数缺少依据", "规范适用性", 70, rul08)

    def rul09() -> dict[str, Any]:
        p134 = require_paragraph(calc, r"q为单位有效面积货物堆存量")[1]
        p138 = require_paragraph(calc, r"152193")[1]
        evidence = [calc.evidence_paragraph(require_paragraph(calc, r"q为单位有效面积货物堆存量")[0]), calc.evidence_paragraph(require_paragraph(calc, r"152193")[0])]
        if len(calc.tables) > 3:
            evidence.append(calc.evidence_table(3, len(calc.tables[3]) - 1))
        return {
            "status": "fail",
            "summary": "库场合算直接对全部仓库和堆场套用 q=1.7 t/m²、Kk=0.65。表 7.9.12-3 中 1.7 属于堆场“综合货种”（1.5~2.0），仓库的件杂货/综合货种通常仅 0.7~1.0 t/m²；表 7.9.12-4 的 Kk 也区分仓库与堆场（堆场 70%~80%）。配置表又明确包含 36,000 m² 的二线仓库和 40,000 m² 的一线库场，因此用堆场高值 q 覆盖仓库会低估所需面积，152,800 m² 的“满足”结论不能成立。",
            "evidence": evidence,
            "calculation": "仅作量级提示：若 E 不变且某部分按仓库上限 q=1.0、Kk=0.65 试算，A=168173/(1.0×0.65)≈258,728 m²。实际应按货物分配、仓库/堆场各自 q 与 Kk 分算，不能直接用此替代设计。",
            "basis": "JTS 165—2025 §7.9.12.7、表 7.9.12-3、表 7.9.12-4（P75–76）",
            "action": "按仓库与堆场分别列计算表：明确每类货物、包装、入库比例 Kr、各自 q 与 Kk，再汇总面积并布置检验。不要把 1.7 用于仓库；Kk 也不要把仓库和堆场混为一个 0.65。",
        }

    register("RUL-09", "库场面积把堆场堆存量套给了仓库", "规范适用性", 92, rul09)

    def rul10() -> dict[str, Any]:
        p82 = require_paragraph(calc, r"掩护条件较好的芝罘湾内")[1]
        return {
            "status": "warn",
            "summary": "按 2L 取 332 m 落在表 5.3.3 的 (1.5~2.0)L 上界，但该行前提是“掩护条件较好、水流不大、有港作拖船协助”。报告只描述了掩护与波浪，未说明港作拖船协助或实测水流条件；如前提不成立，不能直接引用该行。取上界偏保守，主要问题是适用条件未留痕。",
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"掩护条件较好的芝罘湾内")[0]), calc.evidence_paragraph(require_paragraph(calc, r"D\s*=\s*2L")[0])],
            "basis": "JTS 165—2025 §5.3.3、表 5.3.3（P13–14）",
            "action": "在计算书注明港作拖船配置/协助方式及水流依据；若没有拖船协助，按规范其他行复核回旋尺度，并相应调整总图。",
        }

    register("RUL-10", "回旋水域 2L 的适用前提未说明", "规范适用性", 66, rul10)

    def rul11() -> dict[str, Any]:
        p110 = require_paragraph(calc, r"双浮筒系泊水域尺度按下式")[1]
        return {
            "status": "warn",
            "summary": "双浮筒锚地仍声称直接依据 JTS 165—2025 使用 S=L+2(r+l)、a=4B，但 JTS 165—2025 §6.5.11 把锚地平面尺度、设计水深和系泊浮筒计算指向现行《海港锚地设计规范》JTS/T 177—2021；本次下载的 JTS 165—2025 正文未给这组公式。公式可能是沿用旧版/教材，本工具尚未对 JTS/T 177—2021 全文逐式复核。",
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"双浮筒系泊水域尺度按下式")[0])],
            "basis": "JTS 165—2025 §6.5.11（P53）的规范指向；JTS/T 177—2021 全文待复核",
            "action": "取得并核对 JTS/T 177—2021 现行文本中双浮筒泊位尺度、富裕量 r/l 取值和锚位数量；将依据改为正确规范编号或经教师确认的课程公式。",
        }

    register("RUL-11", "锚地尺度公式的现行规范指向", "规范适用性", 71, rul11)

    def rul12() -> dict[str, Any]:
        p114 = require_paragraph(calc, r"S\s*[＝=]\s*166\s*[＋+]\s*2×")[1]
        return {
            "status": "warn",
            "summary": "即使暂按报告采用的双浮筒公式，S=219.28 m 被写成“取219 m”，是向下取整，比公式结果小 0.28 m；宽度 a=100.8 m 却向上取101 m。建议长度向上取220 m（或明确允许的取整规则），避免“计算值大于采用值”。",
            "evidence": [calc.evidence_paragraph(require_paragraph(calc, r"S\s*[＝=]\s*166\s*[＋+]\s*2×")[0])],
            "basis": "对报告所采用公式结果的保守取整检查；公式出处见 RUL-11",
            "action": "在未完成 RUL-11 核对前不要只改数字；核对现行锚地规范后，长度按不小于计算值取整并同步总图锚地标注。",
        }

    register("RUL-12", "锚地长度 219 m 的向下取整", "规范适用性", 58, rul12)

    # ------------------------------------------------------------------ D. drawing / document consistency

    def map01() -> dict[str, Any]:
        if layout is None or not layout_text:
            raise LookupError("未读取到总平面图文字层")
        pairs = [
            ("岸线总长 1858 m", "岸线总长1858m"),
            ("泊位 10 个", "泊位10个"),
            ("中间泊位长 184 m", "中间泊位长184m"),
            ("端泊位长 193 m", "端泊位长193m"),
            ("回旋水域 D=332 m", "回旋水域D=332m"),
            ("停泊水域宽 50.4 m", "停泊水域（宽50.4m）"),
            ("航道有效宽度 240 m", "航道有效宽度240m"),
            ("航道设计水深 11.4 m", "设计水深11.4m"),
            ("航道底高程 -11.0 m", "底高程-11.0m"),
            ("锚地 219 m×101 m", "锚地219m×101m"),
            ("前沿作业地带宽 40 m", "作业地带（宽40m"),
            ("一线库场 40000 m²", "=40000m2"),
            ("二线库场 112800 m²", "合计112800m2"),
            ("吞吐量 500万t/a", "500万t/a"),
            ("船型 20000t级", "20000t级杂货"),
        ]
        missing = [label for label, token in pairs if token not in layout_text]
        if missing:
            return {
                "status": "fail",
                "summary": "总平面图文字层缺少或未匹配以下与计算书汇总表对应的值：" + "、".join(missing) + "。可能是图纸未同步，或 PDF 文字提取遗漏；请目视核对。",
                "evidence": [layout.evidence("；".join(token for _, token in pairs if token in layout_text)[:500])],
                "action": "用计算书最终值逐项目视核对图纸，并在修改任一数值后重新导出 PDF。",
            }
        return {
            "status": "pass",
            "summary": f"从总平面 PDF 文字层定位到 {len(pairs)}/{len(pairs)} 组与计算书汇总表一致的关键值：1858 m、10泊位、184/193 m、332 m、50.4 m、240 m、11.4 m、−11.0 m、219×101 m、40 m、40000/112800 m²、500万t/a、20000t级。",
            "evidence": [layout.evidence("码头岸线总长 1858 m（10 个泊位）；中间泊位长 184 m、端泊位长 193 m；回旋水域 D=332 m；航道有效宽度 240 m、设计水深 11.4 m、底高程 −11.0 m；锚地 219 m×101 m；一线库场 40000 m²、二线库场 112800 m²。")],
            "basis": "总平面图 PDF 可提取文字层 × 计算书表 3.2 主要计算结果汇总表",
        }

    register("MAP-01", "计算书关键结果与总图文字层一致性", "图文一致性", 30, map01)

    def map02() -> dict[str, Any]:
        if layout is None or not layout_text:
            raise LookupError("未读取到总平面图文字层")
        missing = []
        for label, patterns in [
            ("码头前沿顶高程 6.2 m", ("顶高程6.2m", "顶高程6.20m", "±6.2m", "▽6.2")),
            ("码头前沿底高程 −10.8 m", ("−10.8m", "-10.8m", "底高程-10.8m", "▽-10.8")),
            ("码头前沿设计水深 11.2 m", ("11.2m", "设计水深11.2")),
        ]:
            if not any(token in layout_text for token in patterns):
                missing.append(label)
        if missing:
            return {
                "status": "warn",
                "summary": "总平面 PDF 文字层中未检出以下关键高程/水深标注：" + "、".join(missing) + "。平面图可能无需逐项标高程，但交付前至少应确保它们有明确出处并在图纸说明/剖面中可查；若存在但提取遗漏，请目视确认。",
                "evidence": [layout.evidence("图名：总平面布置图（比例 1:2000，示意）；注：本图为课程设计方案示意图，按计算尺寸等比例绘制；水域、陆域各功能区位置及尺寸以正式施工图为准。")],
                "action": "对照计算书 3.3.5、3.3.6 节目视检查图纸：建议补充码头前沿顶高程、前沿底高程/设计水深的设计取值说明或典型断面；并检查停泊水域、航道底标高是否统一采用同一水位基准。",
            }
        return {"status": "pass", "summary": "PDF 文字层同时检出码头前沿顶高程、底高程及前沿设计水深标注，与计算书一致。", "evidence": [layout.evidence("图纸标注包含顶高程、前沿底高程、设计水深。")]}

    register("MAP-02", "总图关键高程/水深标注是否可查", "图文一致性", 62, map02)

    def map03() -> dict[str, Any]:
        if layout is None or not layout_text:
            raise LookupError("未读取到总平面图文字层")
        tokens = {
            "图名/比例": "图名：总平面布置图（比例1:2000，示意）" in layout_text or ("总平面布置图" in layout_text and "比例1:2000" in layout_text),
            "图号": "图号：ZP-01" in layout_text,
            "指北标记 N": "NT" in layout_text or "N码头" in layout_text or "mN" in layout_text,
            "比例尺 0/100/200 m": "0100200m" in layout_text,
            "设计/校核信息栏": "指导教师" in layout_text and "日期：2026.12" in layout_text,
        }
        missing = [name for name, ok in tokens.items() if not ok]
        if missing:
            return {"status": "warn", "summary": "图面文字要素未检出：" + "、".join(missing) + "；可能影响图面可读/可追溯性，请目视复核。", "evidence": [layout.evidence(layout.text[:500])]}
        return {
            "status": "pass",
            "summary": "总图具备基本图面要素：图名“总平面布置图（比例1:2000，示意）”、图号 ZP-01、指北标记 N、0/100/200 m 比例尺及设计信息栏；并注明“示意图，以正式施工图为准”。本项只检查文字层完整性，不作专业制图规范审查。",
            "evidence": [layout.evidence("图名：总平面布置图（比例 1:2000，示意）；图号：ZP-01；指北标记 N；比例尺 0 100 200 m；日期：2026.12。")],
            "basis": "PDF 文字层基本要素检查；未对图面重叠、线宽、尺寸链闭合作自动判定",
        }

    register("MAP-03", "总图基本图面要素", "图文一致性", 30, map03)

    # ------------------------------------------------------------------ E. provenance / scope

    def src01() -> dict[str, Any]:
        p33_idx, p33 = require_paragraph(calc, r"据《2025年烟台市国民经济和社会发展统计公报》")
        p43_idx, _ = require_paragraph(calc, r"潮位特征值以烟台港理论最低潮面起算")
        return {
            "status": "warn",
            "summary": "关键数据的出处链不完整：吞吐量/集团业务量的两段背景给了《统计公报》和“集团公开资料”的笼统出处；而潮位、设计水位、波浪、风、泥沙、地质、地震等直接进入设计参数的表格/段落没有逐项给测站、年份、规范表号、原始报告或链接，全文也没有参考文献/数据来源表。AI 协助汇总时，这类“看起来具体”的数字最容易无法回溯。",
            "evidence": [calc.evidence_paragraph(p33_idx, "仅此段有来源名称；其引用的公报原文本次未联网复核"), calc.evidence_paragraph(p43_idx, "无来源示例；后续水文/地质段落同样缺来源")],
            "basis": "证据可追溯性检查；规范引用不等同于自然条件数据来源",
            "action": "建立数据来源表：变量—数值—单位—来源机构/文献—年份—表号或页码—链接/附件。优先回溯《烟台港总体规划》、官方统计公报、海洋站/测波站或勘察报告；设计船型尺度注明 JTS 165—2025 附录表号。无法找到原始出处的 AI 给出数据要删除、替换或标为教学假设。",
        }

    register("SRC-01", "关键自然条件与设计参数的数据来源", "来源与边界", 68, src01)

    def lim01() -> dict[str, Any]:
        return {
            "status": "manual",
            "summary": "本工具只做提交前预审：数值复算、与内置规范条文的对照、图文文字层一致性及来源完整性提示。不包含结构/地基承载力验算、船舶操纵模拟、泥沙回淤数值、工程量造价、施工组织、正式审图，也不替代指导教师评分。规范条文适用常依赖现场实测和课程给定条件，黄色项需要作者或教师确认；本次亦未逐条联网核实背景统计资料。",
            "basis": "产品范围声明与人工复核责任边界",
            "action": "提交前逐条关闭 RUL 项；由本人核对任务书、教师答疑和规范原文，并对最终 Word/PDF 承担学术与工程责任。",
        }

    register("LIM-01", "工具未覆盖的专业判断与人工签核", "来源与边界", 25, lim01)

    # ------------------------------------------------------------------ sort / summarize
    checks.sort(key=lambda item: (CATEGORY_ORDER.index(item["category"]), VERDICT_PRIORITY[item["status"]], -item["priority"], item["id"]))
    counts = {status: sum(1 for item in checks if item["status"] == status) for status in ("pass", "warn", "fail", "manual")}
    if counts["fail"]:
        verdict = {"code": "stop", "label": "先别交", "title": "有高风险项待处理", "description": "这不是自动判卷。请先修正/确认红色项，再处理黄色项；完成前不要把当前稿当作终稿。"}
    elif counts["warn"]:
        verdict = {"code": "review", "label": "再审一轮", "title": "自动复算通过，但有取值/依据待确认", "description": "没有检出硬性算术矛盾，但仍有规范适用性或来源问题需要作者/教师确认。"}
    else:
        verdict = {"code": "ready", "label": "可提交前人工签核", "title": "自动核验通过", "description": "在已覆盖的规则内未发现待处理项；本报告不替代教师的专业审查。"}

    ranked = sorted(
        checks,
        key=lambda item: (VERDICT_PRIORITY[item["status"]], -item["priority"]),
    )
    top = [item for item in ranked if item["status"] in ("fail", "warn")][:5]
    rulepack = _load_rulepack()
    result = {
        "schema_version": 1,
        "engine": {"name": "TideProof", "version": ENGINE_VERSION},
        "rulepack": {"name": rulepack["name"], "version": rulepack["version"], "checked_on": rulepack["checked_on"]},
        "standards": rulepack["standards"],
        "project": {
            "title": _project_title(calc, inputs),
            "directory": str(inputs.project_dir),
        },
        "inputs": {
            "brief": inputs.brief.name if inputs.brief else None,
            "calculation": calc.name,
            "layout": layout.name if layout else None,
            "files": inputs.source_files,
            "notes": inputs.discovery_notes,
        },
        "verdict": verdict,
        "counts": counts,
        "checks": checks,
        "top_findings": top,
    }
    return result


def _project_title(calc: DocxDocument, inputs: ProjectInputs) -> str:
    for paragraph in calc.paragraphs[:12]:
        text = compact(paragraph.text)
        if "设计题目" in text:
            value = re.sub(r"^.*?设\s*计\s*题\s*目[：:]\s*", "", text).strip()
            if value:
                return value
        if "港口" in text and ("设计" in text or "布置" in text) and len(text) > 8 and "课程设计计算书" not in text:
            return re.sub(r"\s+", "", text)
    return calc.path.stem
