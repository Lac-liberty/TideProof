"""Read-only document loading and evidence helpers for TideProof."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@dataclass
class Paragraph:
    index: int
    text: str
    style: str

    def as_dict(self) -> dict[str, Any]:
        return {"index": self.index, "text": self.text, "style": self.style}


@dataclass
class DocxDocument:
    path: Path
    name: str
    paragraphs: list[Paragraph] = field(default_factory=list)
    tables: list[list[list[str]]] = field(default_factory=list)

    @property
    def text(self) -> str:
        rows = ["\n".join(cell for cell in row) for table in self.tables for row in table]
        return "\n".join([p.text for p in self.paragraphs] + rows)

    def section_for(self, paragraph_index: int) -> str:
        """Return the nearest preceding heading, for human-readable citations."""
        prior = [paragraph for paragraph in self.paragraphs if paragraph.index <= paragraph_index]
        for paragraph in reversed(prior):
            if paragraph.style.lower().startswith("heading") and paragraph.text.strip():
                return re.sub(r"\s+", " ", paragraph.text.strip())[:100]
        return "正文"

    def evidence_paragraph(self, index: int, note: str | None = None) -> dict[str, Any]:
        paragraph = next((item for item in self.paragraphs if item.index == index), None)
        if paragraph is None:
            raise LookupError(f"段落 P{index} 不存在")
        section = self.section_for(index)
        locator = f"{section} · 段落 P{index}"
        if note:
            locator += f"（{note}）"
        return {
            "source": self.name,
            "locator": locator,
            "quote": paragraph.text.strip(),
        }

    def evidence_table(self, table_index: int, row_index: int | None = None) -> dict[str, Any]:
        table = self.tables[table_index]
        locator = f"表 {table_index + 1}"
        if row_index is not None:
            locator += f" 第 {row_index + 1} 行"
            quote = " | ".join(table[row_index])
        else:
            quote = "\n".join(" | ".join(row) for row in table)
        return {"source": self.name, "locator": locator, "quote": quote.strip()}


@dataclass
class PdfDocument:
    path: Path
    name: str
    pages: int
    text: str

    def evidence(self, quote: str, note: str | None = None) -> dict[str, Any]:
        locator = f"总平面图 · PDF 文本层 · 第 1 页"
        if note:
            locator += f"（{note}）"
        return {"source": self.name, "locator": locator, "quote": quote.strip()}


def compact(text: str) -> str:
    """Normalize typographic spaces without destroying semantic line breaks."""
    return re.sub(r"[ \t\u00a0\u3000]+", " ", text).strip()


def squish(text: str) -> str:
    """Remove whitespace for value/label searches in PDF text layers."""
    return re.sub(r"\s+", "", text).replace("＝", "=").replace("—", "-").replace("－", "-")


def load_docx(path: Path) -> DocxDocument:
    import docx  # python-docx, provided by the DSH bundled runtime

    document = docx.Document(str(path))
    paragraphs = [
        Paragraph(i, paragraph.text.strip(), paragraph.style.name if paragraph.style is not None else "")
        for i, paragraph in enumerate(document.paragraphs)
        if paragraph.text.strip()
    ]
    # Keep original indices so evidence P-numbers map directly to python-docx paragraphs.
    tables = [[[cell.text.strip() for cell in row.cells] for row in table.rows] for table in document.tables]
    return DocxDocument(path=path, name=path.name, paragraphs=paragraphs, tables=tables)


def load_pdf(path: Path) -> PdfDocument:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    texts: list[str] = []
    for page in reader.pages:
        try:
            texts.append(page.extract_text() or "")
        except Exception:
            texts.append("")
    return PdfDocument(path=path, name=path.name, pages=len(reader.pages), text="\n".join(texts))


@dataclass
class ProjectInputs:
    project_dir: Path
    brief: DocxDocument | None
    calculation: DocxDocument | None
    layout: PdfDocument | None
    discovery_notes: list[str] = field(default_factory=list)
    source_files: list[dict[str, Any]] = field(default_factory=list)


def _docx_looks_like_brief(document: DocxDocument) -> bool:
    name = document.name.lower()
    text = document.text
    return "任务书" in name or "课程设计要求" in text or ("课程设计内容" in text and "成绩" in text)


def _docx_looks_like_calculation(document: DocxDocument) -> bool:
    name = document.name.lower()
    text = document.text
    return (
        "计算书" in name
        or "课程设计计算书" in text
        or ("主要计算结果汇总" in text and len(document.tables) >= 2)
        or len(text) > 2500 and ("设计水深" in text or "泊位" in text)
    )


def discover_inputs(project_dir: Path) -> ProjectInputs:
    """Find the course-design brief, calculation book, and layout PDF.

    Files are only read. Ambiguous or missing files are reported rather than guessed silently.
    """
    project_dir = project_dir.resolve()
    notes: list[str] = []
    all_docx: list[DocxDocument] = []
    layouts: list[PdfDocument] = []
    source_files: list[dict[str, Any]] = []

    for path in sorted(project_dir.iterdir()):
        if not path.is_file() or path.name.startswith("~$"):
            continue
        suffix = path.suffix.lower()
        if suffix == ".docx":
            try:
                document = load_docx(path)
                all_docx.append(document)
                source_files.append({"name": path.name, "kind": "docx", "bytes": path.stat().st_size})
            except Exception as exc:
                notes.append(f"无法读取 DOCX：{path.name}（{type(exc).__name__}）")
        elif suffix == ".pdf":
            lower = path.name.lower()
            if not any(token in path.name for token in ("布置图", "总平面")) and "layout" not in lower:
                continue
            try:
                pdf = load_pdf(path)
                if "总平面" in path.name or "布置图" in path.name or "泊位" in pdf.text or "码头" in pdf.text:
                    layouts.append(pdf)
                    source_files.append(
                        {"name": path.name, "kind": "layout_pdf", "bytes": path.stat().st_size, "pages": pdf.pages}
                    )
            except Exception as exc:
                notes.append(f"无法读取 PDF：{path.name}（{type(exc).__name__}）")

    brief = next((doc for doc in all_docx if _docx_looks_like_brief(doc)), None)
    calculations = [doc for doc in all_docx if _docx_looks_like_calculation(doc) and doc is not brief]
    calculation = max(calculations, key=lambda d: len(d.text), default=None)
    layout = max(layouts, key=lambda d: len(d.text), default=None)

    if brief is None:
        notes.append("未识别到课程设计任务书 DOCX。")
    if calculation is None:
        notes.append("未识别到计算书 DOCX。")
    if layout is None:
        notes.append("未识别到总平面布置图 PDF。")
    if layout is not None and not layout.text.strip():
        notes.append("总平面图 PDF 没有可提取的文字层，图文一致性无法自动核验。")

    return ProjectInputs(
        project_dir=project_dir,
        brief=brief,
        calculation=calculation,
        layout=layout,
        discovery_notes=notes,
        source_files=source_files,
    )


def find_paragraph(document: DocxDocument | None, pattern: str, flags: int = 0) -> tuple[int, str] | None:
    if document is None:
        return None
    regex = re.compile(pattern, flags)
    for paragraph in document.paragraphs:
        if regex.search(paragraph.text):
            return paragraph.index, paragraph.text
    return None


def require_paragraph(document: DocxDocument, pattern: str, flags: int = 0) -> tuple[int, str]:
    found = find_paragraph(document, pattern, flags)
    if found is None:
        raise LookupError(f"未找到匹配文本：{pattern}")
    return found


def fnum(text: str, pattern: str, flags: int = 0) -> float:
    match = re.search(pattern, text, flags)
    if not match:
        raise LookupError(f"未能提取数值：{pattern}")
    raw = match.group(1).replace("−", "-").replace("－", "-").replace("，", ".").replace(",", "")
    return float(raw)


def fmt(value: float, digits: int = 4) -> str:
    """Compact number formatting for calculations, without binary-float noise."""
    text = f"{value:.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def table_lookup(
    document: DocxDocument | None, required_tokens: Iterable[str], header_hint: str | None = None
) -> tuple[int, int, list[str]] | None:
    """Find a table row containing all tokens; return table index, row index, cells."""
    if document is None:
        return None
    tokens = tuple(required_tokens)
    for ti, table in enumerate(document.tables):
        if header_hint and not any(header_hint in "".join(row) for row in table):
            continue
        for ri, row in enumerate(table):
            joined = " | ".join(row)
            if all(token in joined for token in tokens):
                return ti, ri, row
    return None


def strip_rich_text(text: str) -> str:
    """Normalize whitespace and common fullwidth equals for quotation in reports."""
    return compact(text).replace("＝", "=")
