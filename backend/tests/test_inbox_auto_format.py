"""Offline tests for Inbox auto-titling, pasted Markdown normalization, and format endpoint."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.inbox_format import needs_format_polish, normalize_pasted_markdown
from ai_desk.server import create_app


MESSY_PASTED_FIXTURE = """如果你站在腾讯（0700.HK）股东和机构投资人的视角看这笔 4.48 亿欧元的注资，心态会和看育碧完全不同。

对腾讯这样体量的公司来说，4.48 亿欧元（约 32.5 亿元人民币）本身不会伤筋动骨。

1. 资本配置纪律：这是“抄底优质资产”，还是“沉没成本陷阱”？

这是投资人最敏感的红线。加上 2025 年 11 月投向 Vantage Studios 的 11.6 亿欧元、本次 4.48 亿欧元。

⚬ 为什么不打折？ 育碧母公司股价在 2026 年已经腰斩，且上半年自由现金流仍是 -3.38 亿欧元。
  ⚬ 嵌套核查：Vantage 的举债上限为 1.5 亿欧元。
⚬ 止损线在哪里？ 如果找不到外部接盘方，腾讯会不会被迫充当“最后贷款人”？

如果把这四个问题浓缩成一句话去问腾讯管理层，那就是：“在没有控制权的前提下，这是战略期权还是为 11.6 亿欧元护盘？”
----

一、 验证“资本配置纪律”：钱到底有没有被抽走？

观察变量\t从哪里查\t好信号\t坏信号
1. 第二步再融资出资方与利率\t育碧临时公告（2027 年上半年）\t第三方银团独立承接\t被迫由腾讯二次兜底
2. 关联方拆借与资金划转\t育碧年报附注\t存量 1.77 亿欧元外锁死\t通过新贷款抽回母公司
3. 账面减值变动\t腾讯财报\t估值未下调\t计提大额减值损失

重点盯紧 2027 年 11 月 6.75 亿欧元债券到期兑付。

```text
⚬ 代码块内的符号不应转换
a\tb\tc
----
```
"""

CLEAN_MARKDOWN_FIXTURE = """# 腾讯增资育碧分析

## 核心结论

腾讯本次注资 4.48 亿欧元（约 32.5 亿元人民币），重点观察以下指标：

- 2027 年 11 月 6.75 亿欧元债券兑付情况
- 关联方拆借规模是否锁死在 1.77 亿欧元

| 观察变量 | 从哪里查 |
| --- | --- |
| 关联方拆借 | 育碧年报附注 |
| 账面减值 | 腾讯财报 |
"""


def _make_app(
    tmp_path: Path,
    monkeypatch: Any,
    *,
    llm_transport: httpx.AsyncBaseTransport | None = None,
) -> TestClient:
    data_dir = tmp_path / "state"
    monkeypatch.setenv("AI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    settings = Settings(data_dir=data_dir)
    app = create_app(settings, llm_transport=llm_transport)
    return TestClient(app)


def _sse_reply(text: str) -> httpx.Response:
    sse = (
        f"data: {json.dumps({'choices': [{'delta': {'content': text}}]}, ensure_ascii=False)}\n\n"
        "data: [DONE]\n\n"
    )
    return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})


def test_normalize_pasted_markdown_handles_bullets_tsv_setext_headings_and_fences() -> None:
    normalized, stats = normalize_pasted_markdown(MESSY_PASTED_FIXTURE)

    # Unicode bullets converted with nesting preserved
    assert "- 为什么不打折？" in normalized
    assert "  - 嵌套核查：Vantage 的举债上限为 1.5 亿欧元。" in normalized
    assert "- 止损线在哪里？" in normalized

    # TSV converted into GFM pipe table
    assert "| 观察变量 | 从哪里查 | 好信号 | 坏信号 |" in normalized
    assert "| --- | --- | --- | --- |" in normalized
    assert "| 1. 第二步再融资出资方与利率 | 育碧临时公告（2027 年上半年） | 第三方银团独立承接 | 被迫由腾讯二次兜底 |" in normalized
    assert stats["tables_converted"] >= 1
    assert stats["bullets_converted"] >= 3

    # Setext H2 trap neutralized (blank line before ---)
    assert "护盘？”\n\n---\n\n" in normalized
    assert "\n----\n" not in normalized.split("```text")[0]
    assert stats["hrs_fixed"] >= 1

    # Bare Chinese and standalone numeric sections promoted
    assert "## 一、 验证“资本配置纪律”：钱到底有没有被抽走？" in normalized
    assert "### 1. 资本配置纪律：这是“抄底优质资产”，还是“沉没成本陷阱”？" in normalized

    # Fenced code block completely untouched
    fence_part = normalized.split("```text", 1)[1].split("```", 1)[0]
    assert "⚬ 代码块内的符号不应转换" in fence_part
    assert "a\tb\tc" in fence_part
    assert "----" in fence_part


def test_normalize_does_not_promote_ordered_lists_and_needs_polish_signal() -> None:
    compact_list = "清单如下：\n\n1. 第一项\n2. 第二项\n3. 第三项\n"
    loose_list = "清单如下：\n\n1. 第一项\n\n2. 第二项\n\n3. 第三项\n"
    norm_compact, _ = normalize_pasted_markdown(compact_list)
    norm_loose, _ = normalize_pasted_markdown(loose_list)

    assert "## 1." not in norm_compact
    assert "### 1." not in norm_compact
    assert "## 1." not in norm_loose
    assert "### 1." not in norm_loose

    assert needs_format_polish(MESSY_PASTED_FIXTURE) is True
    assert needs_format_polish(CLEAN_MARKDOWN_FIXTURE) is False


def test_submit_without_title_uses_heuristic_fallback_and_keeps_priority(
    tmp_path: Path, monkeypatch: Any
) -> None:
    client = _make_app(tmp_path, monkeypatch)

    # Empty title + plain text with no H1 -> heuristic title, NOT "未命名报告"
    r1 = client.post(
        "/api/docs",
        json={
            "content": MESSY_PASTED_FIXTURE,
            "format": "markdown",
            "auto_format": False,
        },
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["title"] != "未命名报告"
    assert "腾讯" in d1["title"]
    assert len(d1["title"]) <= 80

    # Whitespace/symbol-only body cannot produce readable title -> falls back to 未命名报告
    r_sym = client.post(
        "/api/docs",
        json={"content": "---\n***\n...", "format": "markdown", "auto_format": False},
    )
    assert r_sym.status_code == 200
    assert r_sym.json()["title"] == "未命名报告"

    # Explicit title / frontmatter / H1 priority unchanged
    r_h1 = client.post(
        "/api/docs",
        json={"content": "# 来自 H1 的标题\n\n正文内容。", "format": "markdown", "auto_format": False},
    )
    assert r_h1.json()["title"] == "来自 H1 的标题"

    r_fm = client.post(
        "/api/docs",
        json={
            "content": "---\ntitle: Frontmatter 标题\n---\n# H1 标题\n\n正文内容。",
            "format": "markdown",
            "auto_format": False,
        },
    )
    assert r_fm.json()["title"] == "Frontmatter 标题"

    r_exp = client.post(
        "/api/docs",
        json={
            "title": "显式标题",
            "content": "---\ntitle: Frontmatter 标题\n---\n# H1 标题\n\n正文内容。",
            "format": "markdown",
            "auto_format": False,
        },
    )
    assert r_exp.json()["title"] == "显式标题"


def test_submit_auto_format_uses_overview_route_and_full_llm_polish(
    tmp_path: Path, monkeypatch: Any
) -> None:
    seen_models: list[str] = []
    expected_title = "腾讯（0700.HK）4.48亿欧元增资育碧：股东视角四问与跟踪清单"
    llm_body = (
        f"# {expected_title}\n\n"
        "如果你站在腾讯（0700.HK）股东和机构投资人的视角看这笔 4.48 亿欧元的注资，心态会和看育碧完全不同。\n\n"
        "对腾讯这样体量的公司来说，4.48 亿欧元（约 32.5 亿元人民币）本身不会伤筋动骨。\n\n"
        "## 1. 资本配置纪律：这是“抄底优质资产”，还是“沉没成本陷阱”？\n\n"
        "这是投资人最敏感的红线。加上 2025 年 11 月投向 Vantage Studios 的 11.6 亿欧元、本次 4.48 亿欧元。\n\n"
        "- **为什么不打折？** 育碧母公司股价在 2026 年已经腰斩，且上半年自由现金流仍是 -3.38 亿欧元。\n"
        "  - 嵌套核查：Vantage 的举债上限为 1.5 亿欧元。\n"
        "- **止损线在哪里？** 如果找不到外部接盘方，腾讯会不会被迫充当“最后贷款人”？\n\n"
        "> 如果把这四个问题浓缩成一句话去问腾讯管理层，那就是：“在没有控制权的前提下，这是战略期权还是为 11.6 亿欧元护盘？”\n\n"
        "---\n\n"
        "## 一、 验证“资本配置纪律”：钱到底有没有被抽走？\n\n"
        "| 观察变量 | 从哪里查 | 好信号 | 坏信号 |\n"
        "| --- | --- | --- | --- |\n"
        "| 1. 第二步再融资出资方与利率 | 育碧临时公告（2027 年上半年） | 第三方银团独立承接 | 被迫由腾讯二次兜底 |\n"
        "| 2. 关联方拆借与资金划转 | 育碧年报附注 | 存量 1.77 亿欧元外锁死 | 通过新贷款抽回母公司 |\n"
        "| 3. 账面减值变动 | 腾讯财报 | 估值未下调 | 计提大额减值损失 |\n\n"
        "重点盯紧 2027 年 11 月 6.75 亿欧元债券到期兑付。\n\n"
        "```text\n⚬ 代码块内的符号不应转换\na\tb\tc\n----\n```\n"
    )

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/chat/completions"):
            payload = json.loads(req.content.decode("utf-8"))
            seen_models.append(str(payload.get("model") or ""))
            return _sse_reply(f"TITLE: {expected_title}\n---CONTENT---\n{llm_body}")
        return httpx.Response(404)

    client = _make_app(tmp_path, monkeypatch, llm_transport=httpx.MockTransport(handler))
    resp = client.post(
        "/api/docs",
        json={
            "content": MESSY_PASTED_FIXTURE,
            "format": "markdown",
        },
    )
    assert resp.status_code == 200, resp.text
    doc = resp.json()
    assert seen_models == ["tokenhub/hy4-flash"]
    assert doc["title"] == expected_title
    assert doc["ingest_meta"]["auto_format"]["mode"] == "llm_full"

    detail = client.get(f"/api/docs/{doc['doc_id']}", params={"include_content": "true"}).json()
    assert "| 观察变量 | 从哪里查 | 好信号 | 坏信号 |" in detail["markdown_content"]
    assert "- **为什么不打折？**" in detail["markdown_content"]

    raw_html = client.get(f"/d/{doc['doc_id']}/raw").text
    assert "<table>" in raw_html
    assert "<ul>" in raw_html
    assert "<h2" in raw_html
    assert "护盘？”</h2>" not in raw_html


def test_lossless_gate_keeps_llm_title_and_falls_back_body(
    tmp_path: Path, monkeypatch: Any
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/chat/completions"):
            shrunk = "# 腾讯增资育碧\n\n摘要：腾讯增资育碧，未来看债务兑付。\n"
            return _sse_reply(
                "TITLE: 腾讯增资育碧：股东四问与跟踪框架\n---CONTENT---\n" + shrunk
            )
        return httpx.Response(404)

    client = _make_app(tmp_path, monkeypatch, llm_transport=httpx.MockTransport(handler))
    resp = client.post(
        "/api/docs",
        json={
            "content": MESSY_PASTED_FIXTURE,
            "format": "markdown",
        },
    )
    assert resp.status_code == 200
    doc = resp.json()
    assert doc["title"] == "腾讯增资育碧：股东四问与跟踪框架"
    assert doc["ingest_meta"]["auto_format"]["mode"] == "deterministic_fallback"

    detail = client.get(f"/api/docs/{doc['doc_id']}", params={"include_content": "true"}).json()
    md = detail["markdown_content"]
    # Original numbers and deterministic normalized structures preserved
    for token in ("4.48", "32.5", "6.75", "1.77", "11.6", "-3.38"):
        assert token in md
    assert "| 观察变量 | 从哪里查 | 好信号 | 坏信号 |" in md
    assert "- 为什么不打折？" in md


def test_long_markdown_uses_title_only_mode(tmp_path: Path, monkeypatch: Any) -> None:
    seen_prompts: list[str] = []
    long_body = ("# 既有长文结构\n\n" if False else "") + ("## 章节\n\n" + ("腾讯持续推进海外长青游戏布局，核心现金流稳健增长。" * 50) + "\n\n") * 12
    assert len(long_body) > 14000

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/chat/completions"):
            payload = json.loads(req.content.decode("utf-8"))
            seen_prompts.append(payload["messages"][-1]["content"])
            return _sse_reply("TITLE: 腾讯海外长青游戏布局长文复盘")
        return httpx.Response(404)

    client = _make_app(tmp_path, monkeypatch, llm_transport=httpx.MockTransport(handler))
    resp = client.post(
        "/api/docs",
        json={
            "content": long_body,
            "format": "markdown",
        },
    )
    assert resp.status_code == 200
    doc = resp.json()
    assert doc["title"] == "腾讯海外长青游戏布局长文复盘"
    assert doc["ingest_meta"]["auto_format"]["mode"] == "title_only"
    assert len(seen_prompts) == 1
    assert len(seen_prompts[0]) < 5000


def test_llm_error_gracefully_degrades_without_blocking_submit(
    tmp_path: Path, monkeypatch: Any
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("upstream unreachable")

    client = _make_app(tmp_path, monkeypatch, llm_transport=httpx.MockTransport(handler))
    resp = client.post(
        "/api/docs",
        json={
            "content": MESSY_PASTED_FIXTURE,
            "format": "markdown",
        },
    )
    assert resp.status_code == 200
    doc = resp.json()
    assert doc["title"] != "未命名报告"
    assert doc["ingest_meta"]["auto_format"]["mode"] == "deterministic_fallback"
    detail = client.get(f"/api/docs/{doc['doc_id']}", params={"include_content": "true"}).json()
    assert "| 观察变量 | 从哪里查 | 好信号 | 坏信号 |" in detail["markdown_content"]
    assert "- 为什么不打折？" in detail["markdown_content"]


def test_html_submission_skips_markdown_auto_format(
    tmp_path: Path, monkeypatch: Any
) -> None:
    called = False

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500)

    client = _make_app(tmp_path, monkeypatch, llm_transport=httpx.MockTransport(handler))
    html_src = "<!doctype html><html><head><title>原生 HTML 报告</title></head><body><p>内容</p></body></html>"
    resp = client.post(
        "/api/docs",
        json={"content": html_src, "format": "html", "auto_format": True},
    )
    assert resp.status_code == 200
    assert called is False
    doc = resp.json()
    assert doc["format"] == "html"
    assert doc["title"] == "原生 HTML 报告"


def test_format_existing_doc_endpoint_preserves_assets_status_and_rejects_html(
    tmp_path: Path, monkeypatch: Any
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/chat/completions"):
            return _sse_reply("TITLE: 腾讯增资育碧股东四问与跟踪表")
        return httpx.Response(404)

    client = _make_app(tmp_path, monkeypatch, llm_transport=httpx.MockTransport(handler))
    png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nKEEPME").decode("ascii")
    created = client.post(
        "/api/docs",
        json={
            "title": "未命名报告",
            "content": MESSY_PASTED_FIXTURE,
            "format": "markdown",
            "auto_format": False,
            "assets": {"assets/chart.png": f"data:image/png;base64,{png_b64}"},
        },
    ).json()
    doc_id = created["doc_id"]
    client.patch(f"/api/docs/{doc_id}", json={"pinned": True, "review_status": "rejected"})

    fmt_resp = client.post(f"/api/docs/{doc_id}/format", json={})
    assert fmt_resp.status_code == 200, fmt_resp.text
    updated = fmt_resp.json()
    assert updated["title"] != "未命名报告"
    assert updated["pinned"] is True
    assert updated["review_status"] == "rejected"
    assert "markdown_content" in updated
    assert "| 观察变量 | 从哪里查 | 好信号 | 坏信号 |" in updated["markdown_content"]
    assert "- 为什么不打折？" in updated["markdown_content"]

    asset_resp = client.get(f"/d/{doc_id}/assets/chart.png")
    assert asset_resp.status_code == 200
    assert asset_resp.content.startswith(b"\x89PNG")

    html_doc = client.post(
        "/api/docs",
        json={"content": "<!doctype html><html><body>Hi</body></html>", "format": "html"},
    ).json()
    bad = client.post(f"/api/docs/{html_doc['doc_id']}/format", json={})
    assert bad.status_code == 400


def test_submit_clean_markdown_default_skips_llm_and_keeps_ingest_meta_clean(
    tmp_path: Path, monkeypatch: Any
) -> None:
    called = False

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500)

    client = _make_app(tmp_path, monkeypatch, llm_transport=httpx.MockTransport(handler))
    resp = client.post(
        "/api/docs",
        json={
            "content": CLEAN_MARKDOWN_FIXTURE,
            "format": "markdown",
            "ingest_meta": {"suggested_wiki": "w1"},
        },
    )
    assert resp.status_code == 200, resp.text
    assert called is False
    doc = resp.json()
    assert doc["title"] == "腾讯增资育碧分析"
    assert doc["ingest_meta"] == {"suggested_wiki": "w1"}


def test_upload_messy_txt_auto_formats_on_save_by_default(
    tmp_path: Path, monkeypatch: Any
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/chat/completions"):
            return _sse_reply("TITLE: 腾讯增资育碧股东四问上传稿")
        return httpx.Response(404)

    client = _make_app(tmp_path, monkeypatch, llm_transport=httpx.MockTransport(handler))
    resp = client.post(
        "/api/docs/upload",
        files={
            "file": (
                "untitled.txt",
                MESSY_PASTED_FIXTURE.encode("utf-8"),
                "text/plain",
            )
        },
    )
    assert resp.status_code == 200, resp.text
    doc = resp.json()
    assert doc["title"] == "腾讯增资育碧股东四问上传稿"
    assert doc["ingest_meta"]["auto_format"]["mode"] == "deterministic_fallback"

    detail = client.get(f"/api/docs/{doc['doc_id']}", params={"include_content": "true"}).json()
    assert "| 观察变量 | 从哪里查 | 好信号 | 坏信号 |" in detail["markdown_content"]
    assert "- 为什么不打折？" in detail["markdown_content"]
