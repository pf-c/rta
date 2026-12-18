from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class RunbookChunk:
    chunk_id: str
    runbook_id: str
    title: str
    section: str
    service_tags: list[str]
    severity_tags: list[str]
    content: str
    source_path: str
    chunk_index: int


@dataclass(slots=True)
class RunbookDocument:
    runbook_id: str
    title: str
    service_tags: list[str]
    severity_tags: list[str]
    source_path: str
    raw_markdown: str
    chunks: list[RunbookChunk]


_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.DOTALL)
_SECTION_RE = re.compile(r"^##\s+(.+)$", re.MULTILINE)


def _parse_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    match = _FRONTMATTER_RE.match(raw.strip())
    if not match:
        return {}, raw
    fm_block, body = match.group(1), match.group(2)
    meta: dict[str, str] = {}
    for line in fm_block.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, body.strip()


def _split_csv(val: str | None) -> list[str]:
    if not val:
        return []
    return [item.strip() for item in val.split(",") if item.strip()]


def parse_runbook_file(path: Path) -> RunbookDocument:
    raw = path.read_text(encoding="utf-8")
    meta, body = _parse_frontmatter(raw)
    runbook_id = meta.get("runbook_id", path.stem.split("-")[0].upper())
    title = meta.get("title", path.stem)
    service_tags = _split_csv(meta.get("service_tags"))
    severity_tags = _split_csv(meta.get("severity_tags"))

    matches = list(_SECTION_RE.finditer(body))
    chunks: list[RunbookChunk] = []

    if not matches:
        chunks.append(
            RunbookChunk(
                chunk_id=f"{runbook_id}#0",
                runbook_id=runbook_id,
                title=title,
                section="Overview",
                service_tags=service_tags,
                severity_tags=severity_tags,
                content=body,
                source_path=path.name,
                chunk_index=0,
            )
        )
    else:
        for idx, m in enumerate(matches):
            section_name = m.group(1).strip()
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
            section_body = body[start:end].strip()
            content = f"[{runbook_id} | {title} | {section_name}]\n{section_body}"
            chunks.append(
                RunbookChunk(
                    chunk_id=f"{runbook_id}#{idx}",
                    runbook_id=runbook_id,
                    title=title,
                    section=section_name,
                    service_tags=service_tags,
                    severity_tags=severity_tags,
                    content=content,
                    source_path=path.name,
                    chunk_index=idx,
                )
            )

    return RunbookDocument(
        runbook_id=runbook_id,
        title=title,
        service_tags=service_tags,
        severity_tags=severity_tags,
        source_path=path.name,
        raw_markdown=raw,
        chunks=chunks,
    )


def load_all_runbooks(runbooks_dir: str | Path) -> list[RunbookDocument]:
    directory = Path(runbooks_dir)
    if not directory.exists():
        return []
    docs: list[RunbookDocument] = []
    for path in sorted(directory.glob("*.md")):
        docs.append(parse_runbook_file(path))
    return docs
