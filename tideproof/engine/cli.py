"""Command-line entry point used by the TideProof DSH plugin and standalone tests."""

from __future__ import annotations

import argparse
import json
import secrets
import sys
from datetime import datetime
from pathlib import Path

from audit import ENGINE_VERSION, run_audit
from render import write_reports


def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False))
    sys.stdout.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TideProof 验潮：港工课设提交前核验（只读原稿）")
    parser.add_argument("project_dir", help="包含任务书、计算书 DOCX 与总平面图 PDF 的目录")
    parser.add_argument("--reports-dir", default=None, help="可选：报告输出目录；默认在项目下新建 tideproof-reports/<报告号>/")
    parser.add_argument("--version", action="version", version=f"TideProof {ENGINE_VERSION}")
    args = parser.parse_args(argv)

    try:
        project_dir = Path(args.project_dir).expanduser().resolve()
        if not project_dir.is_dir():
            raise FileNotFoundError(f"项目目录不存在：{project_dir}")
        result = run_audit(project_dir)
        now = datetime.now().astimezone()
        generated_at = now.strftime("%Y-%m-%d %H:%M:%S %z")
        audit_id = f"TP-{now.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2).upper()}"
        if args.reports_dir:
            output_dir = Path(args.reports_dir).expanduser().resolve()
        else:
            output_dir = project_dir / "tideproof-reports" / audit_id
        result["audit"] = {"id": audit_id, "generated_at": generated_at, "engine_version": ENGINE_VERSION}
        paths = write_reports(result, output_dir, audit_id, generated_at)
        result["audit"]["paths"] = paths
        # Persist the complete result (including output paths) for downstream consumers.
        Path(paths["json"]).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        summary = {
            "ok": True,
            "audit_id": audit_id,
            "generated_at": generated_at,
            "engine_version": ENGINE_VERSION,
            "project_title": result["project"]["title"],
            "verdict": result["verdict"],
            "counts": result["counts"],
            "checks": [
                {
                    "id": item["id"],
                    "title": item["title"],
                    "status": item["status"],
                    "status_label": item["status_label"],
                    "summary": item["summary"],
                    "action": item.get("action", ""),
                }
                for item in result["checks"]
            ],
            "top_findings": result["top_findings"],
            "report_path": paths["markdown"],
            "report_markdown_path": paths["markdown"],
            "report_html_path": paths["html"],
            "report_json_path": paths["json"],
            "review_checklist_path": paths["checklist"],
            "audit_dir": str(output_dir),
            "checked_on": result["rulepack"]["checked_on"],
            "rulepack_version": result["rulepack"]["version"],
        }
        _emit(summary)
        return 0
    except Exception as exc:
        _emit({"ok": False, "error": str(exc), "error_type": type(exc).__name__})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
