"""Offline tests for URL submission and smart article extraction in Inbox."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.inbox_url import should_skip_proxy
from ai_desk.server import create_app


def _make_text_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 80), "Direct PDF URL Test", fontsize=20)
    page.insert_text(
        (72, 120),
        "这是通过远程 PDF 链接抓取的中文测试正文，需要被 PyMuPDF 干净提取为 Markdown，不能出现乱码或二进制头。",
        fontsize=12,
        fontname="china-s",
    )
    data = doc.tobytes()
    doc.close()
    return data


def _init_temp_yapex_ob(root: Path) -> Path:
    (root / "entities").mkdir(parents=True, exist_ok=True)
    (root / "concepts").mkdir(parents=True, exist_ok=True)
    (root / "raw" / "ideas" / "精读").mkdir(parents=True, exist_ok=True)
    (root / "raw" / "公众号文章").mkdir(parents=True, exist_ok=True)
    (root / "raw" / "reports").mkdir(parents=True, exist_ok=True)
    (root / "AGENTS.md").write_text("# AGENTS\n", encoding="utf-8")
    (root / "SCHEMA.md").write_text("# Schema\n", encoding="utf-8")
    (root / "log.md").write_text("# Log\n", encoding="utf-8")
    (root / "index.md").write_text(
        "---\ntitle: Index\ncreated: 2026-08-24\nupdated: 2026-12-24\ntype: meta\ntags: [methodology]\nsources: []\n---\n\n# Index\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(root), "init"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "test@ai-desk.local"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "commit", "-m", "init"], check=True, capture_output=True)
    return root


def _wechat_html_fixture() -> str:
    return """<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8" />
  <meta property="og:title" content="泡泡玛特：下一个百亿利润" />
  <meta name="author" content="谷雨轩言" />
  <title>泡泡玛特：下一个百亿利润</title>
</head>
<body>
  <h1 class="rich_media_title" id="activity-name">泡泡玛特：下一个百亿利润</h1>
  <a id="js_name">谷雨轩言</a>
  <div id="js_content" style="visibility: hidden; opacity: 0; ">
    <section>
      <section>
        <h2>2017—2019：从杂货铺变成潮玩公司</h2>
        <p><strong><span>2017 年，</span></strong>泡泡玛特全年收入 1.58 亿元。</p>
      </section>
      <h2><span><img data-src="https://mmbiz.qpic.cn/sz_mmbiz_png/in_heading_chart/640?wx_fmt=png" /></span></h2>
      <section>
        <p>品牌产品逐步取代第三方产品，详见下表：</p>
        <table>
          <tr><td>年份</td><td>自主产品占比</td><td>第三方占比</td></tr>
          <tr><td>2017</td><td>29.0%</td><td>69.8%</td></tr>
          <tr><td>2018</td><td>66.0%</td><td>31.5%</td></tr>
        </table>
      </section>
      <section>
        <img data-src="https://mmbiz.qpic.cn/sz_mmbiz_png/abc123/640?wx_fmt=png" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" />
        <img />
        <p>核心观点：IP 飞轮决定长期毛利率和复购。</p>
      </section>
      <div style="display: none">隐藏噪声文本不应出现</div>
    </section>
  </div>
  <script>
    var msg_title = '泡泡玛特：下一个百亿利润';
    var nickname = htmlDecode("谷雨轩言");
    var ct = "1798068307";
  </script>
</body>
</html>"""


def test_should_skip_proxy_domestic_vs_overseas() -> None:
    assert should_skip_proxy("mp.weixin.qq.com") is True
    assert should_skip_proxy("xueqiu.com") is True
    assert should_skip_proxy("zhuanlan.zhihu.com") is True
    assert should_skip_proxy("www.cninfo.com.cn") is True
    assert should_skip_proxy("example.substack.com") is False
    assert should_skip_proxy("github.com") is False
    assert should_skip_proxy("blog.example.org") is False


def test_submit_wechat_url_extracts_metadata_tables_images_and_routes_to_mp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ob_repo = _init_temp_yapex_ob(tmp_path / "yapex_ob")
    monkeypatch.setenv(
        "AI_DESK_WIKIS_JSON",
        json.dumps(
            [
                {
                    "id": "yapex_ob",
                    "name": "投研与认知库",
                    "root_path": str(ob_repo),
                    "entry_page": "index.md",
                    "schema_page": "SCHEMA.md",
                    "agents_page": "AGENTS.md",
                    "log_page": "log.md",
                }
            ],
            ensure_ascii=False,
        ),
    )
    cfg = Settings(data_dir=tmp_path / "state", writeback_trigger_hooks=False)
    article_url = "https://mp.weixin.qq.com/s/XtP6j2ug0xa60issf9ylVw"

    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url) == article_url:
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=_wechat_html_fixture(),
            )
        return httpx.Response(404)

    with TestClient(create_app(cfg, url_transport=httpx.MockTransport(handler))) as client:
        resp = client.post("/api/docs/url", json={"url": article_url})
        assert resp.status_code == 200, resp.text
        created = resp.json()
        assert created["format"] == "markdown"
        assert created["title"] == "泡泡玛特：下一个百亿利润"
        assert "微信公众号" in (created["source_hint"] or "")
        assert "谷雨轩言" in (created["source_hint"] or "")

        meta = created["ingest_meta"]
        assert meta["site_kind"] == "wechat_mp"
        assert meta["source_url"] == article_url
        assert meta["published_at"] == "2026-12-24"
        assert meta["author"] == "谷雨轩言"
        assert meta["table_count"] == 1
        assert meta["image_count"] == 2

        detail = client.get(f"/api/docs/{created['doc_id']}?include_content=true")
        assert detail.status_code == 200
        md = detail.json()["markdown_content"]
        assert "## 2017—2019：从杂货铺变成潮玩公司" in md
        assert "\n## \n" not in md
        assert "\n##\n" not in md
        assert "| 年份 | 自主产品占比 | 第三方占比 |" in md
        assert "| --- | --- | --- |" in md
        assert "| 2017 | 29.0% | 69.8% |" in md
        assert "![](https://mmbiz.qpic.cn/sz_mmbiz_png/in_heading_chart/640?wx_fmt=png)" in md
        assert "![](https://mmbiz.qpic.cn/sz_mmbiz_png/abc123/640?wx_fmt=png)" in md
        assert "data:image/gif" not in md
        assert "隐藏噪声文本不应出现" not in md
        assert "核心观点：IP 飞轮决定长期毛利率和复购。" in md

        raw_html = client.get(f"/d/{created['doc_id']}/raw")
        assert raw_html.status_code == 200
        assert '<meta name="referrer" content="no-referrer">' in raw_html.text

        plan_resp = client.post(f"/api/docs/{created['doc_id']}/ingest/plan", json={"wiki_id": "yapex_ob"})
        assert plan_resp.status_code == 200, plan_resp.text
        plan = plan_resp.json()
        assert plan["to_write"][0]["target_rel_path"] == "raw/公众号文章/泡泡玛特：下一个百亿利润.md"

        exec_resp = client.post(f"/api/docs/{created['doc_id']}/ingest/execute", json={"wiki_id": "yapex_ob"})
        assert exec_resp.status_code == 200, exec_resp.text
        saved_path = ob_repo / "raw" / "公众号文章" / "泡泡玛特：下一个百亿利润.md"
        assert saved_path.is_file()
        saved_text = saved_path.read_text(encoding="utf-8")
        assert article_url in saved_text
        assert f"会话:ai-desk/inbox/{created['doc_id']}" in saved_text


def test_submit_generic_article_url_readability_and_relative_links(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=tmp_path / "state")
    url = "https://blog.example.org/posts/moat-analysis"
    html = """<!doctype html>
<html>
<head>
  <title>Moat Analysis - Example Blog</title>
  <meta property="og:site_name" content="Example Blog" />
  <meta name="author" content="Alice" />
  <meta property="article:published_time" content="2026-11-15T10:00:00Z" />
</head>
<body>
  <nav><a href="/">首页导航菜单噪声</a></nav>
  <aside>侧边栏广告订阅推荐</aside>
  <article>
    <h1>Moat Analysis</h1>
    <p>Return on incremental invested capital determines whether growth creates value over decades.</p>
    <blockquote>Pricing power requires low substitution risk and high switching costs.</blockquote>
    <ul>
      <li>Network effects reinforce leadership.</li>
      <li>Scale advantages lower unit cost.</li>
    </ul>
    <pre><code>roic = nopat / invested_capital</code></pre>
    <p>See chart <img src="/img/chart.png" alt="ROIC chart" /> and <a href="/post/2">part two</a>.</p>
  </article>
  <footer>版权所有页脚噪声</footer>
  <script>console.log("noise")</script>
</body>
</html>"""

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=html)

    with TestClient(create_app(cfg, url_transport=httpx.MockTransport(handler))) as client:
        r = client.post("/api/docs/url", json={"url": url})
        assert r.status_code == 200, r.text
        created = r.json()
        assert created["title"] == "Moat Analysis"
        md = client.get(f"/api/docs/{created['doc_id']}?include_content=true").json()["markdown_content"]
        assert "首页导航菜单噪声" not in md
        assert "侧边栏广告订阅推荐" not in md
        assert "版权所有页脚噪声" not in md
        assert "https://blog.example.org/img/chart.png" in md
        assert "https://blog.example.org/post/2" in md
        assert "> Pricing power requires" in md
        assert "- Network effects reinforce leadership." in md
        assert "```" in md
        assert "roic = nopat / invested_capital" in md


def test_submit_gbk_charset_html_page(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=tmp_path / "state")
    url = "https://news.example.cn/article/123"
    html_str = (
        '<html><head><meta charset="gbk"><title>价值投资核心笔记</title></head>'
        "<body><article><h1>价值投资核心笔记</h1>"
        "<p>安全边际是长期投资组合防回撤的第一原则，同时要求现金流真实可验证且负债结构稳健。</p>"
        "</article></body></html>"
    )
    raw = html_str.encode("gbk")

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html"}, content=raw)

    with TestClient(create_app(cfg, url_transport=httpx.MockTransport(handler))) as client:
        r = client.post("/api/docs/url", json={"url": url})
        assert r.status_code == 200, r.text
        created = r.json()
        assert created["title"] == "价值投资核心笔记"
        md = client.get(f"/api/docs/{created['doc_id']}?include_content=true").json()["markdown_content"]
        assert "安全边际是长期投资组合防回撤的第一原则" in md
        assert "\ufffd" not in md


def test_submit_jsonld_article_body_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=tmp_path / "state")
    url = "https://media.example.org/story/jsonld"
    ld = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "NewsArticle",
            "headline": "JSON-LD 备用正文提取测试",
            "datePublished": "2026-12-01T08:00:00Z",
            "author": {"@type": "Person", "name": "Bob"},
            "articleBody": "这段正文放在 JSON-LD 中，当 DOM 容器渲染极少文字时应自动提取出来，保证收件箱能完整阅读并支持 AI 问答和归档。",
        },
        ensure_ascii=False,
    )
    html = f'<html><head><title>JSON-LD 备用正文提取测试</title><script type="application/ld+json">{ld}</script></head><body><div id="app">Loading</div></body></html>'

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=html)

    with TestClient(create_app(cfg, url_transport=httpx.MockTransport(handler))) as client:
        r = client.post("/api/docs/url", json={"url": url})
        assert r.status_code == 200, r.text
        created = r.json()
        assert created["ingest_meta"]["author"] == "Bob"
        assert created["ingest_meta"]["published_at"] == "2026-12-01"
        md = client.get(f"/api/docs/{created['doc_id']}?include_content=true").json()["markdown_content"]
        assert "这段正文放在 JSON-LD 中" in md


def test_submit_direct_pdf_url_and_markdown_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=tmp_path / "state")
    pdf_bytes = _make_text_pdf_bytes()
    pdf_url = "https://example.org/reports/annual.pdf"
    md_url = "https://example.org/notes/letter.md"

    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url) == pdf_url:
            return httpx.Response(
                200,
                headers={"content-type": "application/pdf"},
                content=pdf_bytes,
            )
        if str(req.url) == md_url:
            return httpx.Response(
                200,
                headers={"content-type": "text/markdown; charset=utf-8"},
                text="# 致股东信摘录\n\n保持理性与耐心，持续聚焦资本回报率。",
            )
        return httpx.Response(404)

    with TestClient(create_app(cfg, url_transport=httpx.MockTransport(handler))) as client:
        r_pdf = client.post("/api/docs/url", json={"url": pdf_url})
        assert r_pdf.status_code == 200, r_pdf.text
        c_pdf = r_pdf.json()
        assert c_pdf["ingest_meta"]["fetch_engine"] == "http_pdf"
        md_pdf = client.get(f"/api/docs/{c_pdf['doc_id']}?include_content=true").json()["markdown_content"]
        assert "%PDF-" not in md_pdf
        assert "Direct PDF URL Test" in md_pdf
        assert "这是通过远程 PDF 链接抓取的中文测试正文" in md_pdf

        r_md = client.post("/api/docs/url", json={"url": md_url})
        assert r_md.status_code == 200, r_md.text
        c_md = r_md.json()
        assert c_md["title"] == "致股东信摘录"
        md_raw = client.get(f"/api/docs/{c_md['doc_id']}?include_content=true").json()["markdown_content"]
        assert "保持理性与耐心" in md_raw
        assert md_url in md_raw


def test_submit_url_canonical_dedupe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=tmp_path / "state")

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=_wechat_html_fixture(),
        )

    with TestClient(create_app(cfg, url_transport=httpx.MockTransport(handler))) as client:
        r1 = client.post("/api/docs/url", json={"url": "https://mp.weixin.qq.com/s/abc?utm_source=a&chksm=111"})
        r2 = client.post("/api/docs/url", json={"url": "https://mp.weixin.qq.com/s/abc?utm_source=b&chksm=222"})
        assert r1.status_code == 200 and r2.status_code == 200
        assert r1.json()["doc_id"] == r2.json()["doc_id"]

        r3 = client.post("/api/docs/url", json={"url": "https://mp.weixin.qq.com/s?__biz=a&mid=1&idx=1&sn=x"})
        r4 = client.post("/api/docs/url", json={"url": "https://mp.weixin.qq.com/s?__biz=a&mid=2&idx=1&sn=y"})
        assert r3.status_code == 200 and r4.status_code == 200
        assert r3.json()["doc_id"] != r4.json()["doc_id"]


def test_submit_url_security_and_error_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=tmp_path / "state", inbox_max_content_bytes=2048)

    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if u == "https://example.com/go":
            return httpx.Response(302, headers={"location": "http://127.0.0.1:8785/secret"})
        if u == "https://mp.weixin.qq.com/s/captcha":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<html><body>环境异常 wappoc_appmsgcaptcha 请完成验证</body></html>",
            )
        if u == "https://mp.weixin.qq.com/s/deleted":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<html><body>该内容已被发布者删除</body></html>",
            )
        if u == "https://spa.example.org/app":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text='<html><head><title>App</title></head><body><div id="root"></div></body></html>',
            )
        if u == "https://big.example.org/huge":
            return httpx.Response(
                200,
                headers={"content-type": "text/plain; charset=utf-8"},
                content=b"a" * 3000,
            )
        return httpx.Response(404)

    with TestClient(create_app(cfg, url_transport=httpx.MockTransport(handler))) as client:
        for bad_url in (
            "file:///etc/passwd",
            "ftp://example.com/a",
            "javascript:alert(1)",
            "http://127.0.0.1:8785/api/docs",
            "http://localhost/x",
            "http://10.0.0.1/a",
            "http://169.254.169.254/latest",
            "https://example.com/go",
        ):
            r = client.post("/api/docs/url", json={"url": bad_url})
            assert r.status_code == 400, f"expected 400 for {bad_url}, got {r.status_code}: {r.text}"

        r_cap = client.post("/api/docs/url", json={"url": "https://mp.weixin.qq.com/s/captcha"})
        assert r_cap.status_code == 400
        assert "HTML" in r_cap.text or "复制" in r_cap.text

        r_del = client.post("/api/docs/url", json={"url": "https://mp.weixin.qq.com/s/deleted"})
        assert r_del.status_code == 400
        assert "删除" in r_del.text

        r_spa = client.post("/api/docs/url", json={"url": "https://spa.example.org/app"})
        assert r_spa.status_code == 400

        r_big = client.post("/api/docs/url", json={"url": "https://big.example.org/huge"})
        assert r_big.status_code == 413
