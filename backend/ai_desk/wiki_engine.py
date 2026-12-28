"""Native, self-contained LLM Wiki engine and CLI (`ai-desk wiki`).

Separates generic wiki mechanics (structured layout, frontmatter, index/log updates,
fixed-name `_archive/` rotation, asset storage, and git initialization) from any
personal vault scripts or external sync tools.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

from .wiki_metadata import extract_okf_metadata, patch_frontmatter_metadata, utc_now_rfc3339

PAGE_DIRS: dict[str, str] = {
    "entity": "entities",
    "concept": "concepts",
    "industry": "industries",
    "research": "research",
    "people": "people",
    "topic": "topics",
}

PAGE_SECTIONS: dict[str, str] = {
    "entity": "Entities",
    "concept": "Concepts",
    "industry": "Industries",
    "research": "Research",
    "people": "People",
    "topic": "Topics",
}

VALID_IDEA_CATEGORIES: tuple[str, ...] = (
    "对话产出",
    "随机概念",
    "随机漫步",
    "精读",
    "播客",
    "未分类",
)

FIXED_REPORT_NAMES: frozenset[str] = frozenset({
    "3R分析",
    "排雷报告",
    "公司概览",
    "跟踪台账",
})

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", re.DOTALL)
_DEFAULT_INDEX_TEMPLATE = """# {title}

> 由 AI Desk 原生 LLM Wiki 引擎初始化。遵循 `SCHEMA.md` 结构规范。

## Entities

## Concepts

## Industries

## Research

## People

## Topics
"""

_DEFAULT_SCHEMA_TEMPLATE = """# SCHEMA · 知识库规范

## 目录结构
- `entities/`：公司、机构等实体活页
- `concepts/`：方法论、概念活页
- `industries/`：行业结构与周期活页
- `research/`：专题研究活页
- `people/`：人物观点与思想脉络活页
- `topics/`：跨主题聚合活页
- `raw/reports/{company}/`：公司研究与财报报告（固定名更新自动归档至 `_archive/`）
- `raw/ideas/`：思考、对话沉淀与随机概念
- `raw/mp/`：网页与文章剪藏
- `assets/`：图表与交互 HTML 附件

## Frontmatter 规范
```yaml
---
title: 页面标题
type: entity | concept | industry | research | people | topic | report | raw
updated: YYYY-MM-DD
tags: [tag1, tag2]
sources: [来源]
# 可选（渐进吸收 OKF v0.3）：
# description: 一句话摘要（供索引、检索与卡片优先展示）
# generated: { by: ai-desk/wiki-engine, at: "YYYY-MM-DDTHH:MM:SSZ" }
# verified:
#   - { by: "process:invest-workup-l0", at: "YYYY-MM-DDTHH:MM:SSZ" }
# stale_after: "YYYY-MM-DD"
---
```
"""

_DEFAULT_LOG_TEMPLATE = """# 知识库变更日志

## [{today}] init | 初始化 {title}
- 创建标准 LLM Wiki 目录与索引骨架。
"""


def sanitize_name(name: str, fallback: str = "笔记沉淀") -> str:
    cleaned = (
        (name or "")
        .strip()
        .replace("/", "_")
        .replace(":", "_")
        .replace("#", "")
        .replace("\\", "")
    )
    cleaned = re.sub(r"\s+", " ", cleaned).rstrip("：,，。.、;；")[:80].strip()
    return cleaned or fallback


def _slugify_asset(name: str) -> str:
    s = re.sub(r"[^\w\u4e00-\u9fff.-]+", "-", (name or "").strip()).strip("-. ")[:64]
    return s or "asset"


def has_frontmatter(text: str) -> bool:
    return bool(_FRONTMATTER_RE.match((text or "").lstrip("\ufeff")))


def strip_frontmatter(text: str) -> str:
    raw = (text or "").lstrip("\ufeff")
    m = _FRONTMATTER_RE.match(raw)
    if not m:
        return raw.lstrip("\n")
    return raw[m.end() :].lstrip("\n")


def bump_frontmatter_updated(text: str, today_iso: str) -> str:
    raw = (text or "").lstrip("\ufeff")
    m = _FRONTMATTER_RE.match(raw)
    if not m:
        return raw
    fm = m.group(1)
    if re.search(r"^updated:\s*.*$", fm, flags=re.M):
        fm = re.sub(r"^updated:\s*.*$", f"updated: {today_iso}", fm, count=1, flags=re.M)
    else:
        fm = fm.rstrip("\n") + f"\nupdated: {today_iso}"
    return f"---\n{fm}\n---\n{raw[m.end() :]}"


def _yaml_scalar(val: str) -> str:
    s = str(val or "").replace("\n", " ").strip()
    if not s:
        return '""'
    if any(ch in s for ch in (":", "#", "[", "]", "{", "}", ",", "'", '"', "|", ">")):
        return json.dumps(s, ensure_ascii=False)
    return s


def build_frontmatter(
    *,
    title: str,
    ptype: str,
    tags: list[str] | None = None,
    sources: list[str] | None = None,
    today_iso: str | None = None,
    description: str = "",
    generated_by: str = "",
    generated_at: str = "",
    verified_by: str = "",
    stale_after: str = "",
) -> str:
    day = today_iso or date.today().isoformat()
    clean_tags = [str(t).strip().replace(",", "") for t in (tags or []) if str(t).strip()]
    clean_sources = [str(s).strip().replace(",", " ") for s in (sources or []) if str(s).strip()]
    if not clean_sources:
        clean_sources = ["ai-desk"]
    tags_yaml = "[" + ", ".join(clean_tags) + "]" if clean_tags else "[]"
    sources_yaml = "[" + ", ".join(_yaml_scalar(s) for s in clean_sources) + "]"
    lines = [
        "---",
        f"title: {_yaml_scalar(title)}",
        f"type: {ptype}",
        f"updated: {day}",
    ]
    desc_clean = str(description or "").replace("\n", " ").strip()
    if desc_clean:
        lines.append(f"description: {_yaml_scalar(desc_clean)}")
    lines.append(f"tags: {tags_yaml}")
    lines.append(f"sources: {sources_yaml}")
    gen_by = str(generated_by or "").strip()
    ver_by = str(verified_by or "").strip()
    eff_ts = str(generated_at or "").strip() or (utc_now_rfc3339() if (gen_by or ver_by) else "")
    if gen_by:
        by_val = json.dumps(gen_by, ensure_ascii=False) if any(c in gen_by for c in (":", " ", '"')) else _yaml_scalar(gen_by)
        lines.append(f"generated: {{ by: {by_val}, at: {json.dumps(eff_ts, ensure_ascii=False)} }}")
    if ver_by:
        lines.append("verified:")
        lines.append(f"  - {{ by: {json.dumps(ver_by, ensure_ascii=False)}, at: {json.dumps(eff_ts, ensure_ascii=False)} }}")
    stale_clean = str(stale_after or "").strip()
    if stale_clean:
        lines.append(f"stale_after: {json.dumps(stale_clean, ensure_ascii=False)}")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    parent = path.parent
    for idx in range(2, 1000):
        cand = parent / f"{stem}-{idx}{suffix}"
        if not cand.exists():
            return cand
    raise RuntimeError(f"无法为文件生成唯一路径：{path}")


def _is_git_repo(root: Path) -> bool:
    res = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    return res.returncode == 0 and res.stdout.strip().lower() == "true"


def _ensure_git_initialized(root: Path) -> bool:
    if _is_git_repo(root):
        return False
    if shutil.which("git") is None:
        return False
    subprocess.run(["git", "init", str(root)], stdin=subprocess.DEVNULL, capture_output=True, check=False)
    for key, val in (("user.name", "AI Desk"), ("user.email", "ai-desk@local")):
        chk = subprocess.run(
            ["git", "-C", str(root), "config", "--get", key],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
        )
        if chk.returncode != 0:
            subprocess.run(
                ["git", "-C", str(root), "config", key, val],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=False,
            )
    subprocess.run(["git", "-C", str(root), "add", "-A"], stdin=subprocess.DEVNULL, capture_output=True, check=False)
    subprocess.run(
        ["git", "-C", str(root), "commit", "-m", "init: initialize standard LLM Wiki workspace"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
    )
    return True


def init_llm_wiki(
    root: Path,
    *,
    title: str = "AI Desk Workspace",
    init_git: bool = True,
    today_iso: str | None = None,
) -> dict[str, Any]:
    """Idempotently create a standard LLM Wiki directory skeleton."""
    day = today_iso or date.today().isoformat()
    root_path = Path(root).expanduser().resolve()
    root_path.mkdir(parents=True, exist_ok=True)
    created: list[str] = []

    for sub in (
        *PAGE_DIRS.values(),
        "raw/reports",
        "raw/ideas",
        "raw/mp",
        "assets",
    ):
        d = root_path / sub
        if not d.exists():
            d.mkdir(parents=True, exist_ok=True)
            created.append(f"{sub}/")

    templates = {
        "index.md": _DEFAULT_INDEX_TEMPLATE.format(title=title),
        "SCHEMA.md": _DEFAULT_SCHEMA_TEMPLATE,
        "log.md": _DEFAULT_LOG_TEMPLATE.format(today=day, title=title),
    }
    for fname, content in templates.items():
        fp = root_path / fname
        if not fp.exists():
            fp.write_text(content, encoding="utf-8")
            created.append(fname)

    git_created = _ensure_git_initialized(root_path) if init_git else False
    return {
        "root_path": str(root_path),
        "title": title,
        "created": created,
        "git_initialized": git_created,
    }


def _has_valid_wiki_child(wikis_root: Path) -> bool:
    if not wikis_root.is_dir():
        return False
    for child in wikis_root.iterdir():
        if not child.is_dir() or child.name.startswith("."):
            continue
        if (
            (child / "index.md").is_file()
            or (child / "SCHEMA.md").is_file()
            or (child / "README.md").is_file()
            or (child / ".git").exists()
        ):
            return True
    return False


def ensure_playground_wiki(
    wikis_root: Path,
    *,
    wiki_id: str = "workspace",
    title: str = "AI Desk Playground",
) -> Path | None:
    """Create a default Playground wiki only when wikis_root has no valid wiki yet."""
    root = Path(wikis_root).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    if _has_valid_wiki_child(root):
        return None
    target = root / wiki_id
    init_llm_wiki(target, title=title, init_git=True)
    return target.resolve()


def _append_log(root: Path, action: str, subject: str, rel_paths: list[str], *, today_iso: str) -> str | None:
    log_file = root / "log.md"
    if not log_file.is_file():
        return None
    links_str = "、".join(f"`{p}`" for p in rel_paths)
    entry = (
        f"\n## [{today_iso}] {action} | {subject}\n"
        f"- 变更：{links_str}\n"
    )
    with open(log_file, "a", encoding="utf-8") as fh:
        fh.write(entry)
    return "log.md"


def _update_index_section(
    root: Path,
    *,
    section: str,
    entry_rel: str,
    title: str,
    summary: str = "",
) -> bool:
    idx_file = root / "index.md"
    if not idx_file.is_file():
        return False
    text = idx_file.read_text(encoding="utf-8")
    stem = Path(entry_rel).stem
    if f"[[{stem}" in text or f"]({entry_rel})" in text or f"[[{entry_rel}" in text:
        return False

    bullet = f"- [[{entry_rel}|{title}]]" if title and title != stem else f"- [[{stem}]]"
    if summary.strip():
        bullet += f" — {summary.strip()}"

    heading_pat = re.compile(rf"^(##\s+{re.escape(section)}\b[^\n]*)$", re.MULTILINE)
    m = heading_pat.search(text)
    if m:
        insert_pos = m.end()
        new_text = text[:insert_pos] + f"\n{bullet}" + text[insert_pos:]
    else:
        sep = "\n\n" if text.endswith("\n") else "\n\n"
        new_text = f"{text.rstrip()}{sep}## {section}\n{bullet}\n"
    idx_file.write_text(new_text, encoding="utf-8")
    return True


def write_wiki_page(
    root: Path,
    *,
    page_type: str,
    name: str,
    markdown: str,
    tags: list[str] | None = None,
    sources: list[str] | None = None,
    summary: str = "",
    description: str = "",
    generated_by: str = "ai-desk/wiki-engine",
    generated_at: str = "",
    verified_by: str = "",
    stale_after: str = "",
    today_iso: str | None = None,
) -> list[str]:
    """Create or update a live page under `{page_dir}/{name}.md`, maintaining index.md & log.md."""
    day = today_iso or date.today().isoformat()
    eff_desc = (description or "").strip() or (summary or "").strip()
    eff_gen_at = (generated_at or "").strip() or (utc_now_rfc3339() if (generated_by or verified_by) else "")
    eff_ver_by = (verified_by or "").strip()
    root_res = Path(root).expanduser().resolve()
    ptype = page_type if page_type in PAGE_DIRS else "research"
    folder = PAGE_DIRS[ptype]
    section = PAGE_SECTIONS[ptype]
    safe_name = sanitize_name(name, fallback="未命名活页")
    target = root_res / folder / f"{safe_name}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    body = strip_frontmatter(markdown)

    touched: list[str] = []
    if target.is_file():
        old_text = bump_frontmatter_updated(target.read_text(encoding="utf-8"), day)
        old_text = patch_frontmatter_metadata(
            old_text,
            description=eff_desc if eff_desc else None,
            generated={"by": generated_by, "at": eff_gen_at} if generated_by else None,
            add_verified={"by": eff_ver_by, "at": eff_gen_at} if eff_ver_by else None,
            stale_after=stale_after.strip() if stale_after.strip() else None,
            default_title=safe_name,
            default_type=ptype,
        )
        updated_text = f"{old_text.rstrip()}\n\n---\n\n## 更新 {day}\n\n{body}\n"
        target.write_text(updated_text, encoding="utf-8")
        action = "update"
    else:
        content = (
            build_frontmatter(
                title=safe_name,
                ptype=ptype,
                tags=tags,
                sources=sources,
                today_iso=day,
                description=eff_desc,
                generated_by=generated_by,
                generated_at=eff_gen_at,
                verified_by=eff_ver_by,
                stale_after=stale_after,
            )
            + body
            + "\n"
        )
        target.write_text(content, encoding="utf-8")
        action = "page"

    rel = target.relative_to(root_res).as_posix()
    touched.append(rel)

    if _update_index_section(root_res, section=section, entry_rel=rel, title=safe_name, summary=summary or eff_desc):
        touched.append("index.md")
    log_rel = _append_log(root_res, action, safe_name, [rel], today_iso=day)
    if log_rel:
        touched.append(log_rel)
    return touched


def write_wiki_report(
    root: Path,
    *,
    company: str,
    title: str,
    markdown: str,
    tags: list[str] | None = None,
    sources: list[str] | None = None,
    fixed_name: str = "",
    description: str = "",
    generated_by: str = "ai-desk/wiki-engine",
    generated_at: str = "",
    stale_after: str = "",
    today_iso: str | None = None,
) -> list[str]:
    """Write a company report under `raw/reports/{company}/`; rotate fixed-name priors to `_archive/`."""
    day = today_iso or date.today().isoformat()
    compact = day.replace("-", "")
    root_res = Path(root).expanduser().resolve()
    safe_company = sanitize_name(company, fallback="未分类公司")
    safe_title = sanitize_name(title, fallback="研究报告")
    clean_fixed = sanitize_name(fixed_name, fallback="") if (fixed_name or "").strip() else ""

    report_dir = root_res / "raw" / "reports" / safe_company
    report_dir.mkdir(parents=True, exist_ok=True)
    touched: list[str] = []

    is_fixed = bool(clean_fixed) or (safe_title in FIXED_REPORT_NAMES)
    if is_fixed:
        fname_stem = clean_fixed or safe_title
        base_stem = fname_stem if fname_stem.startswith(f"{safe_company}-") else f"{safe_company}-{fname_stem}"
        target = report_dir / f"{base_stem}.md"
        if target.is_file():
            archive_dir = report_dir / "_archive"
            archive_dir.mkdir(parents=True, exist_ok=True)
            arch_dst = unique_path(archive_dir / f"{base_stem}_归档_{compact}.md")
            target.rename(arch_dst)
            touched.append(arch_dst.relative_to(root_res).as_posix())
    else:
        base_stem = safe_title if safe_title.startswith(f"{safe_company}-") else f"{safe_company}-{safe_title}"
        if not re.search(r"-\d{8}$", base_stem):
            base_stem = f"{base_stem}-{compact}"
        target = unique_path(report_dir / f"{base_stem}.md")

    body = strip_frontmatter(markdown)
    clean_tags = list(tags or ["company"])
    content = (
        build_frontmatter(
            title=clean_fixed or safe_title,
            ptype="report",
            tags=clean_tags,
            sources=sources,
            today_iso=day,
            description=description,
            generated_by=generated_by,
            generated_at=generated_at,
            stale_after=stale_after,
        )
        + body
        + "\n"
    )
    target.write_text(content, encoding="utf-8")
    rel = target.relative_to(root_res).as_posix()
    touched.insert(0, rel)

    log_rel = _append_log(root_res, "report", f"{safe_company} · {clean_fixed or safe_title}", touched, today_iso=day)
    if log_rel:
        touched.append(log_rel)
    return touched


def write_wiki_idea(
    root: Path,
    *,
    title: str,
    category: str = "对话产出",
    markdown: str,
    tags: list[str] | None = None,
    sources: list[str] | None = None,
    description: str = "",
    generated_by: str = "ai-desk/wiki-engine",
    generated_at: str = "",
    stale_after: str = "",
    today_iso: str | None = None,
) -> list[str]:
    day = today_iso or date.today().isoformat()
    root_res = Path(root).expanduser().resolve()
    cat = category if category in VALID_IDEA_CATEGORIES else "对话产出"
    safe_title = sanitize_name(title, fallback="对话沉淀")
    target = unique_path(root_res / "raw" / "ideas" / cat / f"{safe_title}.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    body = strip_frontmatter(markdown)
    content = (
        build_frontmatter(
            title=safe_title,
            ptype="raw",
            tags=tags or ["idea"],
            sources=sources,
            today_iso=day,
            description=description,
            generated_by=generated_by,
            generated_at=generated_at,
            stale_after=stale_after,
        )
        + body
        + "\n"
    )
    target.write_text(content, encoding="utf-8")
    rel = target.relative_to(root_res).as_posix()
    touched = [rel]
    log_rel = _append_log(root_res, "idea", safe_title, [rel], today_iso=day)
    if log_rel:
        touched.append(log_rel)
    return touched


def write_wiki_mp(
    root: Path,
    *,
    title: str,
    markdown: str,
    tags: list[str] | None = None,
    sources: list[str] | None = None,
    description: str = "",
    generated_by: str = "ai-desk/wiki-engine",
    generated_at: str = "",
    stale_after: str = "",
    today_iso: str | None = None,
) -> list[str]:
    day = today_iso or date.today().isoformat()
    compact = day.replace("-", "")
    root_res = Path(root).expanduser().resolve()
    safe_title = sanitize_name(title, fallback="文章剪藏")
    target = unique_path(root_res / "raw" / "mp" / f"{compact}_{safe_title}.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    body = strip_frontmatter(markdown)
    content = (
        build_frontmatter(
            title=safe_title,
            ptype="raw",
            tags=tags or ["article"],
            sources=sources,
            today_iso=day,
            description=description,
            generated_by=generated_by,
            generated_at=generated_at,
            stale_after=stale_after,
        )
        + body
        + "\n"
    )
    target.write_text(content, encoding="utf-8")
    rel = target.relative_to(root_res).as_posix()
    touched = [rel]
    log_rel = _append_log(root_res, "mp", safe_title, [rel], today_iso=day)
    if log_rel:
        touched.append(log_rel)
    return touched


def save_wiki_asset(
    root: Path,
    *,
    content: bytes,
    name: str,
    ext: str,
    company: str = "",
) -> str:
    """Save binary/HTML visual asset directly under `assets/`, returning repo-relative path."""
    root_res = Path(root).expanduser().resolve()
    assets_dir = root_res / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    norm_ext = ext if ext.startswith(".") else (f".{ext}" if ext else ".bin")
    prefix = f"{_slugify_asset(company)}-" if (company or "").strip() else ""
    slug = _slugify_asset(name)
    fname = f"{prefix}{slug}{norm_ext.lower()}"
    dest = assets_dir / fname
    if not dest.is_file() or dest.stat().st_size != len(content):
        dest.write_bytes(content)
    return dest.relative_to(root_res).as_posix()


def _read_cli_body(file_arg: str) -> str:
    if file_arg == "-":
        return sys.stdin.read()
    return Path(file_arg).expanduser().read_text(encoding="utf-8")


def run_wiki_cli(argv: list[str] | None = None) -> int:
    """CLI handler for `ai-desk wiki <subcommand>`."""
    parser = argparse.ArgumentParser(prog="ai-desk wiki", description="Native LLM Wiki CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Initialize a standard LLM Wiki skeleton")
    p_init.add_argument("vault", nargs="?", default=".")
    p_init.add_argument("--title", default="AI Desk Workspace")
    p_init.add_argument("--no-git", action="store_true")
    p_init.add_argument("--json", action="store_true", dest="as_json")

    p_page = sub.add_parser("page", help="Create or update a live wiki page")
    p_page.add_argument("--vault", default=".")
    p_page.add_argument("--type", choices=list(PAGE_DIRS.keys()), default="research")
    p_page.add_argument("--name", required=True)
    p_page.add_argument("--file", default="-")
    p_page.add_argument("--tags", nargs="*", default=[])
    p_page.add_argument("--sources", nargs="*", default=[])
    p_page.add_argument("--summary", default="")
    p_page.add_argument("--description", default="")
    p_page.add_argument("--stale-after", default="", dest="stale_after")
    p_page.add_argument("--generated-by", default="ai-desk/wiki-engine", dest="generated_by")

    p_rep = sub.add_parser("report", help="Write a company report with fixed-name archiving")
    p_rep.add_argument("--vault", default=".")
    p_rep.add_argument("--company", required=True)
    p_rep.add_argument("--title", required=True)
    p_rep.add_argument("--name", default="")
    p_rep.add_argument("--file", default="-")
    p_rep.add_argument("--tags", nargs="*", default=["company"])
    p_rep.add_argument("--sources", nargs="*", default=[])
    p_rep.add_argument("--description", default="")
    p_rep.add_argument("--stale-after", default="", dest="stale_after")
    p_rep.add_argument("--generated-by", default="ai-desk/wiki-engine", dest="generated_by")

    p_idea = sub.add_parser("idea", help="Save an idea or Q&A note under raw/ideas/")
    p_idea.add_argument("--vault", default=".")
    p_idea.add_argument("--title", required=True)
    p_idea.add_argument("--category", default="对话产出")
    p_idea.add_argument("--file", default="-")
    p_idea.add_argument("--tags", nargs="*", default=["idea"])
    p_idea.add_argument("--sources", nargs="*", default=[])
    p_idea.add_argument("--description", default="")
    p_idea.add_argument("--stale-after", default="", dest="stale_after")
    p_idea.add_argument("--generated-by", default="ai-desk/wiki-engine", dest="generated_by")

    p_mp = sub.add_parser("mp", help="Save a clipped article under raw/mp/")
    p_mp.add_argument("--vault", default=".")
    p_mp.add_argument("--title", required=True)
    p_mp.add_argument("--file", default="-")
    p_mp.add_argument("--tags", nargs="*", default=["article"])
    p_mp.add_argument("--sources", nargs="*", default=[])
    p_mp.add_argument("--description", default="")
    p_mp.add_argument("--stale-after", default="", dest="stale_after")
    p_mp.add_argument("--generated-by", default="ai-desk/wiki-engine", dest="generated_by")

    p_verify = sub.add_parser("verify", help="Record verification / description / stale_after metadata on a page")
    p_verify.add_argument("--vault", default=".")
    p_verify.add_argument("--path", required=True)
    p_verify.add_argument("--by", default="process:cli")
    p_verify.add_argument("--description", default=None)
    p_verify.add_argument("--stale-after", default=None, dest="stale_after")
    p_verify.add_argument("--clear-stale-after", action="store_true", dest="clear_stale_after")
    p_verify.add_argument("--json", action="store_true", dest="as_json")

    p_asset = sub.add_parser("asset", help="Copy an asset into assets/")
    p_asset.add_argument("--vault", default=".")
    p_asset.add_argument("--file", required=True)
    p_asset.add_argument("--name", required=True)
    p_asset.add_argument("--company", default="")

    p_lint = sub.add_parser("lint", help="Run built-in 13-item wiki health lint")
    p_lint.add_argument("vault", nargs="?", default=".")
    p_lint.add_argument("--json", action="store_true", dest="as_json")

    args = parser.parse_args(argv)
    if args.cmd == "init":
        res = init_llm_wiki(Path(args.vault), title=args.title, init_git=not args.no_git)
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Initialized LLM Wiki at {res['root_path']} (created {len(res['created'])} items)")
        return 0

    if args.cmd == "page":
        touched = write_wiki_page(
            Path(args.vault),
            page_type=args.type,
            name=args.name,
            markdown=_read_cli_body(args.file),
            tags=list(args.tags or []),
            sources=list(args.sources or []),
            summary=args.summary,
            description=args.description,
            generated_by=args.generated_by,
            stale_after=args.stale_after,
        )
        print(str(Path(args.vault).resolve() / touched[0]))
        return 0

    if args.cmd == "report":
        touched = write_wiki_report(
            Path(args.vault),
            company=args.company,
            title=args.title,
            markdown=_read_cli_body(args.file),
            tags=list(args.tags or []),
            sources=list(args.sources or []),
            fixed_name=args.name,
            description=args.description,
            generated_by=args.generated_by,
            stale_after=args.stale_after,
        )
        print(str(Path(args.vault).resolve() / touched[0]))
        return 0

    if args.cmd == "idea":
        touched = write_wiki_idea(
            Path(args.vault),
            title=args.title,
            category=args.category,
            markdown=_read_cli_body(args.file),
            tags=list(args.tags or []),
            sources=list(args.sources or []),
            description=args.description,
            generated_by=args.generated_by,
            stale_after=args.stale_after,
        )
        print(str(Path(args.vault).resolve() / touched[0]))
        return 0

    if args.cmd == "mp":
        touched = write_wiki_mp(
            Path(args.vault),
            title=args.title,
            markdown=_read_cli_body(args.file),
            tags=list(args.tags or []),
            sources=list(args.sources or []),
            description=args.description,
            generated_by=args.generated_by,
            stale_after=args.stale_after,
        )
        print(str(Path(args.vault).resolve() / touched[0]))
        return 0

    if args.cmd == "verify":
        from .wiki_index import parse_frontmatter, resolve_safe_relpath

        root = Path(args.vault).expanduser().resolve()
        target = resolve_safe_relpath(root, args.path)
        if not target.is_file():
            raise FileNotFoundError(f"页面不存在：{args.path}")
        old_text = target.read_text(encoding="utf-8")
        new_text = patch_frontmatter_metadata(
            old_text,
            description=args.description,
            add_verified={"by": args.by, "at": utc_now_rfc3339()},
            stale_after=args.stale_after,
            clear_stale_after=args.clear_stale_after,
            default_title=target.stem,
        )
        if new_text != old_text:
            target.write_text(new_text, encoding="utf-8")
        fm, _ = parse_frontmatter(new_text)
        meta = extract_okf_metadata(fm)
        payload = {"path": target.relative_to(root).as_posix(), **meta}
        if args.as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(str(target))
        return 0

    if args.cmd == "asset":
        src = Path(args.file).expanduser().resolve()
        rel = save_wiki_asset(
            Path(args.vault),
            content=src.read_bytes(),
            name=args.name,
            ext=src.suffix,
            company=args.company,
        )
        print(str(Path(args.vault).resolve() / rel))
        return 0

    if args.cmd == "lint":
        from .writeback import _run_builtin_lint_sync

        root = Path(args.vault).expanduser().resolve()
        wiki = {
            "id": root.name,
            "root_path": str(root),
            "entry_page": "index.md",
            "schema_page": "SCHEMA.md",
            "log_page": "log.md",
        }
        report = _run_builtin_lint_sync(root, wiki)
        if args.as_json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            counts = report.get("counts") or {}
            print(f"Wiki lint ({root}): pages={report.get('total_pages', 0)} counts={json.dumps(counts, ensure_ascii=False)}")
        return 0

    return 2
