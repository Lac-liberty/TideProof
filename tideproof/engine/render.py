"""Render TideProof audit results as offline, self-contained reports."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from audit import CATEGORY_ORDER, STATUS_LABEL, STATUS_SYMBOL


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _ev_html(evidence: list[dict[str, Any]]) -> str:
    if not evidence:
        return ""
    pieces = []
    for ev in evidence:
        pieces.append(
            f'<blockquote><div class="ev-loc">{esc(ev.get("source", ""))} · {esc(ev.get("locator", ""))}</div>'
            f'<p>{esc(ev.get("quote", ""))}</p></blockquote>'
        )
    return (
        f'<details class="evidence"><summary>原文证据 <span>{len(evidence)} 处</span></summary>'
        + "".join(pieces)
        + "</details>"
    )


def _check_detail_html(item: dict[str, Any], *, is_pass: bool = False) -> str:
    status = item["status"]
    cid = esc(item["id"])
    if is_pass:
        inner = (
            f'<summary><span class="pass-line"><span class="dot pass">✓</span><span class="cid">{cid}</span>'
            f'<span class="pass-title">{esc(item["title"])}</span><span class="pass-arrow">＋</span></span></summary>'
            '<div class="pass-body">'
            f'<p>{esc(item["summary"])}</p>'
        )
        if item.get("calculation"):
            inner += f'<div class="formula"><code>{esc(item["calculation"])}</code></div>'
        if item.get("basis"):
            inner += f'<p class="basis"><b>依据</b> {esc(item["basis"])}</p>'
        inner += _ev_html(item.get("evidence", [])) + "</div>"
        return f'<details class="check pass" id="{cid}" data-status="pass">{inner}</details>'

    calculation = f'<div class="formula"><b>复算 / 对照</b><code>{esc(item["calculation"])}</code></div>' if item.get("calculation") else ""
    basis = f'<div class="basis"><b>依据</b> {esc(item["basis"])}</div>' if item.get("basis") else ""
    action = f'<div class="action"><b>下一步怎么做</b><p>{esc(item["action"])}</p></div>' if item.get("action") else ""
    return (
        f'<article class="check {status}" id="{cid}" data-status="{status}">'
        f'<div class="check-head"><span class="status-pill {status}">{STATUS_SYMBOL[status]} {STATUS_LABEL[status]}</span><span class="cid">{cid}</span></div>'
        f'<h3>{esc(item["title"])}</h3>'
        f'<p class="summary">{esc(item["summary"])}</p>'
        f'<div class="check-grid">{calculation}{basis}</div>'
        f'{action}{_ev_html(item.get("evidence", []))}'
        "</article>"
    )


def _action_rows(result: dict[str, Any]) -> str:
    rows = []
    for item in result["top_findings"]:
        state = item["status"]
        rows.append(
            f'<a class="action-row {state}" href="#{esc(item["id"])}">'
            f'<span class="status-pill {state}">{esc(item["status_label"])}</span>'
            f'<span class="action-id">{esc(item["id"])}</span>'
            f'<span class="action-text"><strong>{esc(item["title"])}</strong>'
            f'<small>{esc(item["summary"])}</small></span><span class="arrow">↗</span></a>'
        )
    return "".join(rows)


def render_html(result: dict[str, Any], audit_id: str, generated_at: str) -> str:
    verdict = result["verdict"]
    counts = result["counts"]
    project = result["project"]
    inputs = result["inputs"]
    rulepack = result["rulepack"]
    total = sum(counts.values())
    file_rows = []
    if inputs.get("brief"):
        file_rows.append(("任务书", inputs["brief"]))
    if inputs.get("calculation"):
        file_rows.append(("计算书", inputs["calculation"]))
    if inputs.get("layout"):
        file_rows.append(("总平面图", inputs["layout"]))
    file_chips = "".join(f'<span class="file-chip"><b>{esc(kind)}</b>{esc(name)}</span>' for kind, name in file_rows)

    category_html = []
    for ci, category in enumerate(CATEGORY_ORDER, start=1):
        group = [item for item in result["checks"] if item["category"] == category]
        if not group:
            continue
        parts = []
        passes = [item for item in group if item["status"] == "pass"]
        others = [item for item in group if item["status"] != "pass"]
        for item in others:
            parts.append(_check_detail_html(item))
        if passes:
            parts.append(f'<div class="pass-group"><div class="pass-label"><span>已复算一致</span><i></i><small>{len(passes)} 项 · 点击展开过程</small></div>')
            parts.extend(_check_detail_html(item, is_pass=True) for item in passes)
            parts.append("</div>")
        category_html.append(
            f'<section class="category"><div class="section-kicker">{ci:02d}</div><h2>{esc(category)}</h2>'
            f'<p class="section-sub">{len(group)} 项检查</p><div class="check-list">{"".join(parts)}</div></section>'
        )

    notes_html = ""
    if inputs.get("notes"):
        notes_html = '<div class="note-box"><b>读取说明</b><ul>' + "".join(f"<li>{esc(n)}</li>" for n in inputs["notes"]) + "</ul></div>"

    template = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>验潮 TideProof · 交付核验报告</title>
<style>
:root{--ink:#122a3c;--navy:#0b2a41;--navy-2:#123f58;--teal:#0c8f89;--teal-2:#0b726e;--teal-soft:#e7f6f3;--gold:#d99a2b;--amber:#a45c05;--amber-soft:#fff3d9;--red:#b23c36;--red-soft:#fcebe9;--muted:#5f7381;--line:#d9e3e7;--paper:#f3f1eb;--white:#fff;--shadow:0 12px 40px rgba(15,44,63,.08);--radius:20px}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--paper);color:var(--ink);font-family:"Segoe UI","Microsoft YaHei","PingFang SC","Noto Sans SC",sans-serif;line-height:1.65;-webkit-font-smoothing:antialiased}
a{color:inherit;text-decoration:none}
button{font:inherit}
.wrap{width:min(1120px,calc(100% - 40px));margin:auto}
.hero{position:relative;overflow:hidden;color:#f3fbfc;background:radial-gradient(circle at 86% 18%,rgba(20,179,164,.28),transparent 26%),radial-gradient(circle at 8% 100%,rgba(217,154,43,.17),transparent 28%),linear-gradient(135deg,#081f31 0%,#0c3047 58%,#0e4554 100%);border-radius:0 0 34px 34px}
.hero:after{content:"";position:absolute;inset:0;pointer-events:none;opacity:.35;background-image:repeating-radial-gradient(ellipse at 104% 72%,transparent 0 26px,rgba(131,226,214,.19) 27px 28px,transparent 29px 46px)}
.hero .wrap{position:relative;z-index:1;padding-top:30px;padding-bottom:42px}
.topline{display:flex;align-items:center;justify-content:space-between;gap:20px}
.brand{display:flex;align-items:center;gap:11px;font-weight:750;letter-spacing:.02em;font-size:19px}
.brand svg{width:34px;height:34px}
.brand small{font-weight:500;opacity:.68;margin-left:4px;font-size:12px;letter-spacing:.12em}
.eyebrow{font-size:12px;letter-spacing:.15em;padding:7px 13px;border:1px solid rgba(255,255,255,.25);border-radius:999px;color:#cbe6e5}
.hero-grid{display:grid;grid-template-columns:1.55fr .8fr;gap:40px;align-items:end;padding-top:58px}
.overline{font-size:12px;letter-spacing:.24em;color:#8bd7d1;font-weight:700;margin-bottom:9px}
.hero h1{font-family:Georgia,"Songti SC","SimSun",serif;font-weight:700;font-size:clamp(48px,7vw,92px);line-height:1.04;margin:0 0 16px;letter-spacing:-.035em}
.hero h1 em{font-style:normal;color:#f1bd56}
.hero-lead{font-size:clamp(17px,2vw,22px);line-height:1.7;max-width:680px;margin:0;color:#dceeef}
.hero-side{border-left:1px solid rgba(255,255,255,.18);padding-left:28px;padding-bottom:4px}
.hero-side .big{font-family:Georgia,"Times New Roman",serif;font-size:76px;line-height:1;color:#f1bd56;font-weight:700}
.hero-side .big span{font-size:24px;margin-left:5px;color:#f9dfa7}
.hero-side p{margin:8px 0 0;color:#c4dcdd;font-size:14px}
.project-strip{display:flex;flex-wrap:wrap;align-items:center;gap:10px 22px;margin-top:32px;padding-top:20px;border-top:1px solid rgba(255,255,255,.14);font-size:13px;color:#bdd3d8}
.project-strip strong{color:#fff;font-size:15px}
.project-strip .meta{font-variant-numeric:tabular-nums}
.project-strip .dot{width:4px;height:4px;border-radius:50%;background:#5fbdb6;display:inline-block;margin-right:7px;vertical-align:middle}
main{padding:28px 0 60px}
.verdict{background:var(--white);border-radius:var(--radius);box-shadow:var(--shadow);padding:28px 30px;display:grid;grid-template-columns:1fr auto;gap:24px;align-items:center;border:1px solid rgba(16,58,80,.06)}
.verdict .label{font-size:12px;font-weight:800;letter-spacing:.15em;color:var(--red)}
.verdict h2{font-size:24px;line-height:1.35;margin:5px 0 8px}
.verdict p{margin:0;color:var(--muted);font-size:14px;max-width:760px}
.counts{display:grid;grid-template-columns:repeat(4,minmax(90px,1fr));gap:10px}
.count{background:#f7faf9;border-radius:15px;padding:13px 16px;text-align:center;border:1px solid var(--line);cursor:pointer;transition:.15s}
.count:hover{transform:translateY(-2px);border-color:#a9c2cd}
.count b{display:block;font:700 30px/1.2 Georgia,serif}
.count span{font-size:12px;color:var(--muted);font-weight:700;letter-spacing:.06em}
.count.fail b{color:var(--red)}.count.warn b{color:var(--amber)}.count.pass b{color:var(--teal)}.count.manual b{color:#667784}
.scope-note{margin:15px 3px 0;color:var(--muted);font-size:13px;display:flex;gap:10px;align-items:flex-start}
.scope-note .ico{flex:none;width:18px;height:18px;border-radius:50%;background:#dce9ed;color:#31556a;font-size:12px;font-weight:800;display:grid;place-items:center;margin-top:2px}
.section{margin-top:38px}
.section-title{display:flex;align-items:end;justify-content:space-between;gap:20px;margin-bottom:14px}
.section-title h2{font:700 28px/1.3 Georgia,"Songti SC",serif;margin:0}
.section-title p{margin:0;color:var(--muted);font-size:13px}
.actions{display:grid;grid-template-columns:repeat(2,1fr);gap:12px}
.action-main{grid-column:span 2}
.action-row{display:grid;grid-template-columns:auto auto 1fr auto;gap:12px;align-items:center;background:#fff;padding:17px 19px;border-radius:16px;border:1px solid var(--line);box-shadow:0 6px 20px rgba(20,57,72,.04);transition:.16s}
.action-row:hover{transform:translateY(-2px);border-color:#9fbcc8}
.action-row.fail{border-left:4px solid var(--red)}
.action-row.warn{border-left:4px solid var(--gold);border-radius:8px 16px 16px 8px}
.action-id{font:700 12px/1 ui-monospace,Consolas,monospace;color:var(--muted);letter-spacing:.03em}
.action-text strong{display:block;font-size:16px;margin-bottom:3px}
.action-text small{display:block;color:var(--muted);font-size:13px;line-height:1.6;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.arrow{font-size:19px;color:#6b8390}
.status-pill{display:inline-flex;align-items:center;white-space:nowrap;border-radius:999px;padding:4px 10px;font-size:12px;font-weight:800;letter-spacing:.03em}
.status-pill.fail{background:var(--red-soft);color:var(--red)}
.status-pill.warn{background:var(--amber-soft);color:var(--amber)}
.status-pill.pass{background:var(--teal-soft);color:var(--teal-2)}
.status-pill.manual{background:#e9eef2;color:#526977}
.filters{position:sticky;top:12px;z-index:10;display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;margin:34px 0 6px;padding:10px;background:rgba(255,255,255,.9);backdrop-filter:blur(10px);border:1px solid var(--line);border-radius:999px;box-shadow:0 7px 24px rgba(18,48,61,.06)}
.filter-buttons{display:flex;flex-wrap:wrap;gap:4px}
.filter-btn{border:0;background:transparent;padding:8px 14px;border-radius:999px;color:var(--muted);font-weight:700;font-size:13px;cursor:pointer}
.filter-btn[aria-pressed="true"]{background:var(--navy);color:#fff}
.filter-note{font-size:12px;color:var(--muted);padding-right:12px}
.category{margin-top:36px;scroll-margin-top:90px}
.section-kicker{font:700 12px/1 ui-monospace,Consolas,monospace;color:var(--teal);letter-spacing:.12em;margin-bottom:6px}
.category h2{font:700 28px/1.3 Georgia,"Songti SC",serif;margin:0;display:inline-block}
.section-sub{display:inline-block;margin:0 0 0 12px;color:var(--muted);font-size:13px}
.check-list{display:grid;gap:12px;margin-top:15px}
.check{background:#fff;border:1px solid var(--line);border-radius:17px;padding:22px 24px;scroll-margin-top:95px;box-shadow:0 5px 20px rgba(17,50,66,.035)}
.check.fail{border-top:4px solid var(--red);padding-top:19px}
.check.warn{border-top:4px solid var(--gold);padding-top:19px}
.check.manual{border-top:4px solid #8798a3;padding-top:19px}
.check-head{display:flex;align-items:center;gap:9px;margin-bottom:8px}
.cid{font:700 12px/1 ui-monospace,Consolas,monospace;color:#617985;letter-spacing:.04em}
.check h3{font-size:20px;line-height:1.45;margin:0 0 8px}
.summary{margin:0;color:#243e50;font-size:15px;line-height:1.85}
.check-grid{margin-top:13px;display:grid;gap:8px}
.formula,.basis{font-size:13px;color:var(--muted);line-height:1.7}
.formula b,.basis b,.action b{color:#314c5e;font-size:12px;letter-spacing:.04em;margin-right:8px}
.formula code{font:500 13px/1.7 ui-monospace,"Cascadia Mono",Consolas,monospace;color:#1b5360;background:#eef7f6;border-radius:7px;padding:4px 7px;white-space:pre-wrap;overflow-wrap:anywhere}
.action{margin-top:13px;background:#f3f8f8;border-radius:11px;padding:12px 14px;border-left:3px solid #6fb5b1}
.action p{display:inline;margin:0;font-size:14px;color:#193d4d}
.evidence{margin-top:13px;border-top:1px dashed #cddde2;padding-top:11px}
.evidence summary{cursor:pointer;font-size:12px;color:var(--muted);font-weight:700;user-select:none}
.evidence summary span{font-weight:500;margin-left:4px}
.evidence blockquote{margin:11px 0 0;padding:12px 15px;border-left:3px solid #88a8b7;background:#f8fafb;border-radius:0 8px 8px 0;color:#2e4a5c;font-size:13px}
.evidence blockquote p{margin:3px 0 0;white-space:pre-wrap;overflow-wrap:anywhere}
.ev-loc{font-size:11px;color:#748994;font-weight:700;letter-spacing:.01em}
.pass-group{margin-top:5px;background:#f8faf9;border:1px solid #dce8e7;border-radius:16px;overflow:hidden}
.pass-label{display:flex;align-items:center;gap:10px;padding:12px 17px;color:#39706e;font-size:12px;font-weight:800;letter-spacing:.05em}
.pass-label i{height:1px;flex:1;background:#d6e4e3}
.pass-label small{font-weight:500;color:#829694;letter-spacing:0}
.check.pass{padding:0;border:0;border-radius:0;background:transparent;box-shadow:none;border-top:1px solid #e3eceb}
.check.pass summary{list-style:none;cursor:pointer;display:flex;align-items:center;gap:9px;padding:11px 17px}
.check.pass summary::-webkit-details-marker{display:none}
.pass-line{display:flex;align-items:center;gap:9px;width:100%}
.dot.pass{width:20px;height:20px;border-radius:50%;display:grid;place-items:center;background:#d5efeb;color:#0b726e;font-size:12px;font-weight:900}
.pass-title{font-size:13px;font-weight:650;color:#365362;flex:1}
.pass-arrow{font-size:15px;color:#829997;transition:.15s}
.check.pass[open] .pass-arrow{transform:rotate(45deg)}
.pass-body{padding:0 17px 15px 46px;color:var(--muted);font-size:13px}
.pass-body p{margin:0 0 8px}
.pass-body .formula{margin:6px 0 8px}
.source-strip{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:14px}
.source-card{background:#edf3f5;border-radius:14px;padding:16px 18px;font-size:13px;color:#405c6b}
.source-card b{display:block;color:#17384a;font-size:13px;margin-bottom:3px}
.source-card a{color:#0b726e;text-decoration:underline;text-underline-offset:3px;overflow-wrap:anywhere}
.note-box{margin-top:15px;background:#fff9ea;border:1px solid #f0deb3;border-radius:14px;padding:14px 18px;font-size:13px;color:#665535}
.note-box ul{margin:5px 0 0;padding-left:20px}
footer{margin-top:44px;padding-top:22px;border-top:1px solid var(--line);color:var(--muted);font-size:12px;line-height:1.8}
.footer-brand{display:flex;align-items:center;gap:8px;color:#21495d;font-weight:800;font-size:14px;margin-bottom:6px}
.footer-brand svg{width:23px;height:23px}
body[data-filter="fail"] .check:not(.fail),body[data-filter="warn"] .check:not(.warn),body[data-filter="pass"] .check:not(.pass),body[data-filter="manual"] .check:not(.manual){display:none}
body[data-filter="fail"] .category:not(:has(.fail)),body[data-filter="warn"] .category:not(:has(.warn)),body[data-filter="pass"] .category:not(:has(.pass)),body[data-filter="manual"] .category:not(:has(.manual)){display:none}
body[data-filter="fail"] .action-row:not(.fail),body[data-filter="warn"] .action-row:not(.warn),body[data-filter="pass"] .action-row:not(.pass),body[data-filter="manual"] .action-row:not(.manual){display:none}
@media(max-width:820px){.hero-grid{grid-template-columns:1fr;gap:25px;padding-top:42px}.hero-side{border-left:0;border-top:1px solid rgba(255,255,255,.18);padding:18px 0 0;display:flex;gap:12px;align-items:baseline}.hero-side p{margin:0}.verdict{grid-template-columns:1fr}.actions{grid-template-columns:1fr}.action-main{grid-column:auto}.source-strip{grid-template-columns:1fr}.filter-note{display:none}}
@media(max-width:560px){.wrap{width:min(100% - 24px,1120px)}.hero .wrap{padding-top:20px;padding-bottom:28px}.eyebrow{display:none}.brand small{display:none}.project-strip{display:block;line-height:2}.project-strip>*{display:block}.counts{grid-template-columns:repeat(2,1fr)}.count{padding:10px}.verdict{padding:22px 20px}.check{padding:18px}.action-row{grid-template-columns:auto auto 1fr}.action-row .arrow{display:none}.action-text small{-webkit-line-clamp:3}.filters{border-radius:18px}.filter-btn{padding:7px 10px}.section-title{display:block}.section-title p{margin-top:5px}}
@media print{body{background:#fff;color:#111}.hero{border-radius:0;print-color-adjust:exact}.filters,.filter-note{display:none!important}.check{box-shadow:none;break-inside:avoid}.wrap{width:100%}.action-row{break-inside:avoid}}
</style>
</head>
<body data-filter="all">
<header class="hero">
  <div class="wrap">
    <div class="topline">
      <div class="brand">
        <svg viewBox="0 0 36 36" aria-hidden="true"><path d="M18 3.5C22.2 6.1 26.3 7.2 30 7.5V17.2C30 24.4 25.3 29.6 18 32.5C10.7 29.6 6 24.4 6 17.2V7.5C9.7 7.2 13.8 6.1 18 3.5Z" fill="none" stroke="#86ded4" stroke-width="2.5" stroke-linejoin="round"/><path d="M9.3 22.3C12 20.3 14.3 20.3 16.8 22.3C19.3 24.3 21.6 24.3 24.1 22.3C25.3 21.3 26.5 20.9 27.8 21.2" fill="none" stroke="#86ded4" stroke-width="2.2" stroke-linecap="round"/><path d="M11.8 12.6L16.2 17L24.5 8.7" fill="none" stroke="#f1bd56" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>
        <span>验潮 <small>TIDEPROOF</small></span>
      </div>
      <div class="eyebrow">港工课设 · 提交前核验</div>
    </div>
    <div class="hero-grid">
      <div>
        <div class="overline">交付核验报告 / PRE-SUBMISSION AUDIT</div>
        <h1>$HERO_LABEL<span>。</span></h1>
        <p class="hero-lead">$HERO_LEAD</p>
      </div>
      <div class="hero-side"><div class="big">$FAIL_COUNT<span>项高风险</span></div><p>先处理红色项，再看黄色项。<br>不要把“AI 写完了”当成“可以交了”。</p></div>
    </div>
    <div class="project-strip"><strong>$PROJECT_TITLE</strong><span><i class="dot"></i>报告号 $AUDIT_ID</span><span class="meta">生成于 $GENERATED_AT</span><span><i class="dot"></i>规则包 $RULE_VERSION</span></div>
  </div>
</header>
<main class="wrap">
  <section class="verdict">
    <div><div class="label">结论 · $VERDICT_LABEL</div><h2>$VERDICT_TITLE</h2><p>$VERDICT_DESCRIPTION</p></div>
    <div class="counts">
      <button class="count fail" data-jump="fail" title="只看高风险"><b>$FAIL_COUNT</b><span>高风险</span></button>
      <button class="count warn" data-jump="warn" title="只看待确认"><b>$WARN_COUNT</b><span>待确认</span></button>
      <button class="count pass" data-jump="pass" title="只看已通过"><b>$PASS_COUNT</b><span>通过</span></button>
      <button class="count manual" data-jump="manual" title="只看需人工"><b>$MANUAL_COUNT</b><span>需人工</span></button>
    </div>
  </section>
  <div class="scope-note"><span class="ico">i</span><span><b>绿色只代表“这条规则内复算一致”，不是对整份课设的合格背书。</b>黄色是规范适用条件或依据缺口，需作者/教师确认；红色是数值、表值或结论的明确冲突。共 $TOTAL 项自动检查，全部基于本地规则与原文证据。</span></div>
  $NOTES

  <section class="section">
    <div class="section-title"><h2>先看这几件事</h2><p>按风险排序 · 点击跳到详细证据</p></div>
    <div class="actions">$ACTION_ROWS</div>
  </section>

  <nav class="filters" aria-label="筛选核验结果">
    <div class="filter-buttons">
      <button class="filter-btn" data-filter="all" aria-pressed="true">全部 $TOTAL</button>
      <button class="filter-btn" data-filter="fail" aria-pressed="false">高风险 $FAIL_COUNT</button>
      <button class="filter-btn" data-filter="warn" aria-pressed="false">待确认 $WARN_COUNT</button>
      <button class="filter-btn" data-filter="pass" aria-pressed="false">通过 $PASS_COUNT</button>
      <button class="filter-btn" data-filter="manual" aria-pressed="false">需人工 $MANUAL_COUNT</button>
    </div><div class="filter-note">离线报告 · 无追踪 · 无外部脚本</div>
  </nav>
  $CATEGORY_HTML

  <section class="section">
    <div class="section-title"><h2>规则基线</h2><p>规范状态核对日 $CHECKED_ON</p></div>
    <div class="source-strip">
      <div class="source-card"><b>$STD1_TITLE</b>$STD1_BODY</div>
      <div class="source-card"><b>JTS/T 177—2021 · 海港锚地设计规范</b>仅核对 JTS 165—2025 §6.5.11 的引用指向，未取得全文逐式复核。锚地公式列为待确认，不作“已合规”结论。<br><b>边界</b>数值复算结果可复现；规范适用性仍需结合实测条件与教师要求。</div>
    </div>
  </section>

  <footer>
    <div class="footer-brand"><svg viewBox="0 0 36 36" aria-hidden="true"><path d="M18 3.5C22.2 6.1 26.3 7.2 30 7.5V17.2C30 24.4 25.3 29.6 18 32.5C10.7 29.6 6 24.4 6 17.2V7.5C9.7 7.2 13.8 6.1 18 3.5Z" fill="none" stroke="#0c8f89" stroke-width="2.5" stroke-linejoin="round"/><path d="M11.8 12.6L16.2 17L24.5 8.7" fill="none" stroke="#d99a2b" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>TideProof 验潮</div>
    AI 负责提速，证据负责托底。本报告由确定性规则引擎在本地生成，不调用外部模型或网络；输入原稿未被修改。报告是提交前预审，不替代指导教师的专业审查与学术责任。<br>
    Engine $ENGINE_VERSION · Rulepack $RULE_VERSION · $GENERATED_AT · $INPUT_SUMMARY
  </footer>
</main>
<script>
(function(){
  var buttons=document.querySelectorAll('.filter-btn');
  function setFilter(name){
    document.body.dataset.filter=name;
    buttons.forEach(function(b){b.setAttribute('aria-pressed',String(b.dataset.filter===name));});
    if(name==='pass'){document.querySelectorAll('details.pass').forEach(function(d){d.open=true;});}
  }
  buttons.forEach(function(b){b.addEventListener('click',function(){setFilter(b.dataset.filter);});});
  document.querySelectorAll('[data-jump]').forEach(function(b){b.addEventListener('click',function(){setFilter(b.dataset.jump);});});
})();
</script>
</body>
</html>
"""
    standard = result["standards"][0]
    replacements = {
        "$HERO_LABEL": esc(verdict["label"]),
        "$HERO_LEAD": esc(verdict["title"] + "。" + verdict["description"].split("。")[0] + "。"),
        "$FAIL_COUNT": str(counts["fail"]),
        "$WARN_COUNT": str(counts["warn"]),
        "$PASS_COUNT": str(counts["pass"]),
        "$MANUAL_COUNT": str(counts["manual"]),
        "$TOTAL": str(total),
        "$PROJECT_TITLE": esc(project["title"]),
        "$AUDIT_ID": esc(audit_id),
        "$GENERATED_AT": esc(generated_at),
        "$RULE_VERSION": esc(rulepack["version"]),
        "$VERDICT_LABEL": esc(verdict["label"]),
        "$VERDICT_TITLE": esc(verdict["title"]),
        "$VERDICT_DESCRIPTION": esc(verdict["description"]),
        "$NOTES": notes_html,
        "$ACTION_ROWS": _action_rows(result),
        "$CATEGORY_HTML": "".join(category_html),
        "$CHECKED_ON": esc(rulepack["checked_on"]),
        "$STD1_TITLE": "JTS 165—2025 · 海港总体设计规范",
        "$STD1_BODY": (
            f"交通运输部公告 2025 年第 73 号：2025-12-03 发布、2026-02-01 施行，原 JTS 165—2013 同时废止。"
            f'<br>官方公告：<a href="{esc(standard["source_url"])}" target="_blank" rel="noreferrer">{esc(standard["source_url"])}</a>'
        ),
        "$ENGINE_VERSION": esc(result["engine"]["version"]),
        "$INPUT_SUMMARY": esc(" / ".join(name for _, name in file_rows)),
    }
    for token, value in replacements.items():
        template = template.replace(token, value)
    return template


def render_markdown(result: dict[str, Any], audit_id: str, generated_at: str) -> str:
    v = result["verdict"]
    c = result["counts"]
    lines = [
        "# 验潮 TideProof｜港工课设交付核验报告",
        "",
        f"> **结论：{v['label']}——{v['title']}**  ",
        f"> {v['description']}",
        "",
        f"- 项目：{result['project']['title']}",
        f"- 报告号：`{audit_id}`",
        f"- 生成时间：{generated_at}",
        f"- 规则包：{result['rulepack']['name']} `{result['rulepack']['version']}`（规范状态核对日 {result['rulepack']['checked_on']}）",
        f"- 文件：任务书 `{result['inputs'].get('brief') or '未读取'}`；计算书 `{result['inputs'].get('calculation') or '未读取'}`；总平面图 `{result['inputs'].get('layout') or '未读取'}`",
        "",
        "## 一眼看懂",
        "",
        "| 高风险 | 待确认 | 已通过 | 需人工 |",
        "|---:|---:|---:|---:|",
        f"| {c['fail']} | {c['warn']} | {c['pass']} | {c['manual']} |",
        "",
        "**阅读规则：** 绿色只表示“这条规则内复算一致”，不是整份课设的合格背书；黄色是规范适用条件/依据缺口；红色是数值、表值或结论的明确冲突。本报告是提交前预审，不替代教师审阅。",
        "",
        "## 先处理高风险项",
        "",
    ]
    fails = [item for item in result["checks"] if item["status"] == "fail"]
    for item in fails:
        lines += [
            f"### {item['id']} {item['title']}",
            "",
            item["summary"],
            "",
        ]
        if item.get("calculation"):
            lines += [f"**复算 / 对照：** `{item['calculation']}`", ""]
        if item.get("basis"):
            lines += [f"**依据：** {item['basis']}", ""]
        if item.get("action"):
            lines += [f"**下一步：** {item['action']}", ""]
        for ev in item.get("evidence", [])[:2]:
            lines += [f"> 原文（{ev['source']} · {ev['locator']}）：{_clip_md(ev['quote'])}", ""]

    lines += ["## 需要作者 / 教师确认的项", ""]
    warns = [item for item in result["checks"] if item["status"] == "warn"]
    for item in warns:
        lines += [
            f"### {item['id']} {item['title']}",
            "",
            item["summary"],
            "",
            f"- **依据：** {item.get('basis') or '见对应原文'}",
        ]
        if item.get("calculation"):
            lines += [f"- **复算 / 对照：** `{item['calculation']}`"]
        if item.get("action"):
            lines += [f"- **下一步：** {item['action']}"]
        lines.append("")

    lines += ["## 已通过的数值与一致性检查", ""]
    for item in result["checks"]:
        if item["status"] == "pass":
            lines.append(f"- **{item['id']} {item['title']}**：{item['summary']}")
    lines += ["", "## 工具边界与人工签核", ""]
    for item in result["checks"]:
        if item["status"] == "manual":
            lines += [f"- **{item['id']} {item['title']}**：{item['summary']}"]
    notes = result["inputs"].get("notes") or []
    if notes:
        lines += ["", "## 文件读取说明", ""] + [f"- {note}" for note in notes]
    lines += [
        "",
        "## 规则基线",
        "",
        "- 《海港总体设计规范》JTS 165—2025：交通运输部公告 2025 年第 73 号，2026-02-01 施行，替代 JTS 165—2013。官方公告：https://xxgk.mot.gov.cn/2020/jigou/syj/202512/t20251231_4194886.html",
        "- 《海港锚地设计规范》JTS/T 177—2021：仅核对 JTS 165—2025 §6.5.11 的引用指向，未取得全文逐式复核。",
        "",
        f"由 TideProof 验潮确定性规则引擎 v{result['engine']['version']} 在本地生成；不调用外部模型/网络，不修改原稿。",
        "",
    ]
    return "\n".join(lines)


def _clip_md(text: str, limit: int = 300) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def render_checklist(result: dict[str, Any]) -> str:
    lines = [
        "# 验潮 TideProof｜交付前人工复核清单",
        "",
        f"项目：{result['project']['title']}",
        "",
        "用法：先在计算书/图纸里逐项修正或补依据，再把方框改为 `[x]`。",
        "",
        "## 高风险：未关闭前不要交",
        "",
    ]
    for item in [i for i in result["checks"] if i["status"] == "fail"]:
        lines += [f"- [ ] **{item['id']} {item['title']}**", f"  - 改什么：{item.get('action') or item['summary']}", "  - 文件位置：________　修改人确认：________"]
    lines += ["", "## 待确认：逐项写依据或请教教师", ""]
    for item in [i for i in result["checks"] if i["status"] == "warn"]:
        lines += [f"- [ ] **{item['id']} {item['title']}**", f"  - 确认什么：{item.get('action') or item['summary']}", "  - 结论/依据：____________________________"]
    lines += [
        "",
        "## 必做人工签核",
        "",
        "- [ ] 对照任务书检查评分点是否全部覆盖（船长/泊位/航道、水域及陆域、计算文本及平面图）。",
        "- [ ] 逐项目视核对总平面图的尺寸链、功能区重叠/越界、标注与计算书最终值一致。",
        "- [ ] 确认全部背景数据、设计船型表、自然条件表的原始来源，并保留截图/附件。",
        "- [ ] 若使用 AI 辅助，按学校要求如实说明；本人核对公式、数字、引用与最终 Word/PDF。",
        "- [ ] 请指导教师确认课程设计允许的取值、取整与简化规则；本工具不替代教师意见。",
        "",
        "> TideProof 验潮只做确定性的提交前预审，不提供正式审图、结构/地基验算或“保证正确”的结论。",
        "",
    ]
    return "\n".join(lines)


def write_reports(result: dict[str, Any], output_dir: Path, audit_id: str, generated_at: str) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "json": output_dir / "report.json",
        "markdown": output_dir / "report.md",
        "html": output_dir / "report.html",
        "checklist": output_dir / "review_checklist.md",
    }
    paths["json"].write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    paths["markdown"].write_text(render_markdown(result, audit_id, generated_at), encoding="utf-8")
    paths["html"].write_text(render_html(result, audit_id, generated_at), encoding="utf-8")
    paths["checklist"].write_text(render_checklist(result), encoding="utf-8")
    return {key: str(value) for key, value in paths.items()}
