"""Smart URL submission fetcher and HTML-to-Markdown article extractor for AI Desk Inbox."""

from __future__ import annotations

import asyncio
import datetime
import html as html_lib
import ipaddress
import json
import re
import socket
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from .config import Settings
from .inbox_pdf import extract_pdf_bytes_to_markdown, is_pdf_bytes
from .inbox_store import InvalidDocumentError, PayloadTooLargeError

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_MAX_REDIRECTS = 8
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_TRACKING_PARAM_EXACT = frozenset(
    {
        "spm",
        "chksm",
        "scene",
        "mpshare",
        "srcid",
        "sharer_shareinfo",
        "sharer_shareinfo_first",
        "poc_token",
        "wx_header",
        "isappinstalled",
    }
)
_DOMESTIC_DOMAINS = (
    "qq.com",
    "weixin.qq.com",
    "mp.weixin.qq.com",
    "qpic.cn",
    "zhihu.com",
    "xueqiu.com",
    "36kr.com",
    "huxiu.com",
    "caixin.com",
    "wallstreetcn.com",
    "jiemian.com",
    "sspai.com",
    "juejin.cn",
    "csdn.net",
    "cnblogs.com",
    "jianshu.com",
    "douban.com",
    "weibo.com",
    "bilibili.com",
    "eastmoney.com",
    "futunn.com",
    "moomoo.com",
    "xiaohongshu.com",
    "toutiao.com",
    "163.com",
    "sohu.com",
    "baidu.com",
    "yuque.com",
    "feishu.cn",
    "dingtalk.com",
    "gitee.com",
    "hkexnews.hk",
    "gelonghui.com",
    "jin10.com",
    "yicai.com",
    "stcn.com",
    "thepaper.cn",
    "cninfo.com.cn",
)

_NOISE_TAGS = frozenset(
    {"script", "style", "noscript", "template", "svg", "iframe", "form", "nav", "footer", "aside"}
)
_SKIP_INNER_TAGS = frozenset(
    {"script", "style", "noscript", "template", "svg", "button", "input", "select", "textarea", "form", "iframe"}
)
_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "dd",
        "details",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "ul",
    }
)
_NOISE_ATTR_RE = re.compile(
    r"(?:^|[\s_-])(?:comment|comments|sidebar|widget|share|social|subscribe|newsletter|advert|adsense|promo|related-post|related-articles|breadcrumb|cookie|toolbar|recommend|footer-nav)(?:$|[\s_-])",
    re.IGNORECASE,
)
_DISPLAY_NONE_RE = re.compile(r"display\s*:\s*none\b", re.IGNORECASE)
_META_CHARSET_RE = re.compile(rb'<meta[^>]+charset=["\']?\s*([A-Za-z0-9._-]+)', re.IGNORECASE)
_HTTP_EQUIV_CHARSET_RE = re.compile(
    rb'<meta[^>]+content=["\'][^"\']*charset=\s*([A-Za-z0-9._-]+)', re.IGNORECASE
)
_HEADER_CHARSET_RE = re.compile(r"charset\s*=\s*['\"]?([A-Za-z0-9._-]+)", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"(?<!\d)(20\d{2}|19\d{2})[-/](\d{1,2})[-/](\d{1,2})(?!\d)")
_HTML_START_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b)", re.IGNORECASE)
_TRAILING_SITE_RE = re.compile(r"\s+(?:[-—–|_·])\s+[^-—–|_·]{1,40}$")
_WECHAT_CAPTCHA_MARKERS = ("环境异常", "wappoc_appmsgcaptcha", "secitptpage")
_WECHAT_DELETED_MARKERS = (
    "该内容已被发布者删除",
    "此内容因违规无法查看",
    "此内容已被投诉",
    "该公众号已被冻结",
    "此内容发送失败无法查看",
)
_UTC8 = datetime.timezone(datetime.timedelta(hours=8))

_KNOWN_SITE_SELECTORS: list[tuple[tuple[str, ...], str, str, list[str]]] = [
    (("github.com", "gist.github.com"), "github", "GitHub", ["article.markdown-body", ".markdown-body", "#readme article"]),
    (("zhihu.com",), "zhihu", "知乎", [".Post-RichText", ".RichContent-inner"]),
    (("xueqiu.com",), "xueqiu", "雪球", [".article__bd__detail", ".article__bd"]),
    (("substack.com",), "substack", "Substack", [".body.markup", ".available-content"]),
    (("36kr.com",), "36kr", "36氪", [".articleDetailContent"]),
    (("sspai.com",), "sspai", "少数派", [".content.wangEditor-txt"]),
    (("huxiu.com",), "huxiu", "虎嗅", [".article__content"]),
    (("medium.com",), "medium", "Medium", ["article"]),
]
_SEMANTIC_SELECTORS = (
    "article",
    '[itemprop="articleBody"]',
    "main",
    '[role="main"]',
    ".post-content",
    ".article-content",
    ".entry-content",
    ".markdown-body",
    ".prose",
)


def _host_matches(host: str, domain: str) -> bool:
    h = (host or "").strip().lower().rstrip(".")
    d = domain.strip().lower().rstrip(".")
    return h == d or h.endswith(f".{d}")


def should_skip_proxy(host: str) -> bool:
    """Return True for domestic Chinese domains that should bypass the HTTP proxy."""
    h = (host or "").strip().lower().rstrip(".")
    if not h:
        return False
    if h.endswith(".cn"):
        return True
    return any(_host_matches(h, dom) for dom in _DOMESTIC_DOMAINS)


def _is_tracking_param(key: str) -> bool:
    k = (key or "").strip().lower()
    return k.startswith("utm_") or k in _TRACKING_PARAM_EXACT


def validate_and_normalize_url(raw_url: str) -> tuple[str, str]:
    """Validate an http(s) URL and return (fetch_url, canonical_url)."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        raise InvalidDocumentError("请输入有效的网址（以 http:// 或 https:// 开头）")
    parts = urlsplit(cleaned)
    scheme = (parts.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise InvalidDocumentError("仅支持抓取 http:// 或 https:// 链接")
    host = (parts.hostname or "").strip().lower()
    if not host:
        raise InvalidDocumentError("网址缺少有效域名")

    port = parts.port
    default_port = 80 if scheme == "http" else 443
    netloc_host = f"[{host}]" if ":" in host else host
    norm_netloc = netloc_host if (port is None or port == default_port) else f"{netloc_host}:{port}"
    orig_netloc = parts.netloc if port is not None else netloc_host
    if parts.username or parts.password:
        orig_netloc = parts.netloc

    path = parts.path or "/"
    fetch_url = urlunsplit((scheme, orig_netloc, path, parts.query, ""))

    filtered_pairs = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not _is_tracking_param(k)
    ]
    filtered_pairs.sort(key=lambda item: (item[0], item[1]))
    canonical_query = urlencode(filtered_pairs, doseq=True)
    canonical_path = path.rstrip("/") if path != "/" else "/"
    canonical_url = urlunsplit((scheme, norm_netloc, canonical_path, canonical_query, ""))
    return fetch_url, canonical_url


def _is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def assert_safe_public_host(host: str, *, skip_dns: bool = False) -> None:
    """Block localhost, .local, private, loopback, link-local, and reserved IPs."""
    h = (host or "").strip().lower().rstrip(".")
    if not h:
        raise InvalidDocumentError("网址域名不能为空")
    if h == "localhost" or h.endswith(".localhost") or h.endswith(".local"):
        raise InvalidDocumentError(f"出于安全限制，不允许抓取本地或内网地址：{h}")

    try:
        ip_obj = ipaddress.ip_address(h)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if _is_blocked_ip(ip_obj):
            raise InvalidDocumentError(f"出于安全限制，不允许抓取内网或保留地址：{h}")
        return

    if skip_dns:
        return

    try:
        infos = socket.getaddrinfo(h, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise InvalidDocumentError(f"无法解析域名 {h}：{exc}") from exc

    if not infos:
        raise InvalidDocumentError(f"无法解析域名 {h}")

    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        addr_str = str(sockaddr[0]).split("%", 1)[0]
        try:
            resolved_ip = ipaddress.ip_address(addr_str)
        except ValueError:
            continue
        if _is_blocked_ip(resolved_ip):
            raise InvalidDocumentError(f"出于安全限制，域名 {h} 指向内网或保留地址，已拦截")


def _decode_bytes_with_charset(raw: bytes, content_type: str) -> str:
    candidates: list[str] = []
    m_hdr = _HEADER_CHARSET_RE.search(content_type or "")
    if m_hdr:
        candidates.append(m_hdr.group(1).strip().lower())
    head = raw[:4096]
    m_meta = _META_CHARSET_RE.search(head) or _HTTP_EQUIV_CHARSET_RE.search(head)
    if m_meta:
        try:
            candidates.append(m_meta.group(1).decode("ascii", errors="ignore").strip().lower())
        except Exception:
            pass

    norm_candidates: list[str] = []
    for enc in candidates:
        if not enc:
            continue
        if enc in {"gb2312", "gbk"}:
            enc = "gb18030"
        if enc not in norm_candidates:
            norm_candidates.append(enc)
    for fallback in ("utf-8-sig", "gb18030"):
        if fallback not in norm_candidates:
            norm_candidates.append(fallback)

    for enc in norm_candidates:
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


async def fetch_url_bytes(
    raw_url: str,
    *,
    max_bytes: int,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[bytes, str, str, str]:
    """Fetch remote URL safely with manual redirects, SSRF guards, and smart proxy bypass."""
    current_url, _ = validate_and_normalize_url(raw_url)
    skip_dns = transport is not None
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/markdown,text/plain;q=0.8,application/pdf;q=0.8,*/*;q=0.5",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }

    for hop in range(_MAX_REDIRECTS + 1):
        fetch_url, canonical_url = validate_and_normalize_url(current_url)
        parsed = urlsplit(fetch_url)
        host = parsed.hostname or ""
        assert_safe_public_host(host, skip_dns=skip_dns)
        skip_proxy = should_skip_proxy(host)
        timeout = httpx.Timeout(25.0, connect=10.0)

        try:
            async with httpx.AsyncClient(
                follow_redirects=False,
                timeout=timeout,
                trust_env=not skip_proxy,
                transport=transport,
            ) as client:
                async with client.stream("GET", fetch_url, headers=headers) as resp:
                    if resp.status_code in _REDIRECT_STATUSES:
                        location = (resp.headers.get("location") or "").strip()
                        if not location:
                            raise InvalidDocumentError(f"目标页面返回 {resp.status_code} 重定向但缺少 Location")
                        if hop >= _MAX_REDIRECTS:
                            raise InvalidDocumentError("重定向次数过多（超过 8 次），已停止抓取")
                        current_url = urljoin(fetch_url, location)
                        continue

                    if resp.status_code >= 400:
                        hint = ""
                        if resp.status_code == 403:
                            hint = "（站点可能启用了反爬或需要登录）"
                        elif resp.status_code == 404:
                            hint = "（页面不存在或已删除）"
                        elif resp.status_code == 429:
                            hint = "（请求过于频繁，请稍后重试）"
                        raise InvalidDocumentError(f"抓取失败：目标站点返回 HTTP {resp.status_code}{hint}")

                    content_length_raw = resp.headers.get("content-length") or ""
                    if content_length_raw.isdigit() and int(content_length_raw) > max_bytes:
                        raise PayloadTooLargeError("目标页面体积超过收件箱大小上限")

                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in resp.aiter_bytes():
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > max_bytes:
                            raise PayloadTooLargeError("目标页面体积超过收件箱大小上限")
                        chunks.append(chunk)

                    content_type = str(resp.headers.get("content-type") or "").strip()
                    return b"".join(chunks), content_type, fetch_url, canonical_url
        except (InvalidDocumentError, PayloadTooLargeError):
            raise
        except httpx.TimeoutException as exc:
            raise InvalidDocumentError("抓取超时：目标站点响应过慢，请稍后重试") from exc
        except httpx.HTTPError as exc:
            raise InvalidDocumentError(f"网络请求失败：{exc}") from exc

    raise InvalidDocumentError("重定向次数过多，已停止抓取")


def _normalize_date(raw: str | int | None) -> str:
    if raw is None:
        return ""
    s = str(raw).strip()
    if not s:
        return ""
    if s.isdigit() and len(s) in {10, 13}:
        try:
            ts = int(s) / (1000.0 if len(s) == 13 else 1.0)
            return datetime.datetime.fromtimestamp(ts, tz=_UTC8).strftime("%Y-%m-%d")
        except (OverflowError, OSError, ValueError):
            pass
    m = _ISO_DATE_RE.search(s)
    if m:
        year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return datetime.date(year, month, day).isoformat()
        except ValueError:
            pass
    return ""


def _parse_json_ld(soup: BeautifulSoup) -> dict[str, Any]:
    out: dict[str, Any] = {}
    items: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = script.string or script.get_text() or ""
        raw = raw.strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        queue: list[Any] = [data]
        while queue:
            cur = queue.pop(0)
            if isinstance(cur, list):
                queue.extend(cur)
            elif isinstance(cur, dict):
                if isinstance(cur.get("@graph"), list):
                    queue.extend(cur["@graph"])
                items.append(cur)

    for obj in items:
        typ = str(obj.get("@type") or "").lower()
        if any(k in typ for k in ("article", "blogposting", "newsarticle", "report", "scholarlyarticle")) or obj.get("articleBody"):
            if not out.get("title") and obj.get("headline"):
                out["title"] = str(obj["headline"]).strip()
            if not out.get("articleBody") and obj.get("articleBody"):
                out["articleBody"] = str(obj["articleBody"]).strip()
            if not out.get("published_at"):
                out["published_at"] = _normalize_date(obj.get("datePublished") or obj.get("dateModified"))
            if not out.get("author"):
                auth = obj.get("author")
                if isinstance(auth, str):
                    out["author"] = auth.strip()
                elif isinstance(auth, dict):
                    out["author"] = str(auth.get("name") or "").strip()
                elif isinstance(auth, list):
                    names = [
                        (a.get("name") if isinstance(a, dict) else str(a))
                        for a in auth
                    ]
                    out["author"] = ", ".join(str(n).strip() for n in names if str(n or "").strip())
            if not out.get("site_name") and isinstance(obj.get("publisher"), dict):
                out["site_name"] = str(obj["publisher"].get("name") or "").strip()
    return out


def _meta_content(soup: BeautifulSoup, *names: str) -> str:
    for name in names:
        tag = soup.find("meta", attrs={"property": re.compile(f"^{re.escape(name)}$", re.I)})
        if tag and tag.get("content"):
            val = str(tag["content"]).strip()
            if val:
                return val
        tag = soup.find("meta", attrs={"name": re.compile(f"^{re.escape(name)}$", re.I)})
        if tag and tag.get("content"):
            val = str(tag["content"]).strip()
            if val:
                return val
    return ""


def _extract_wechat_metadata(soup: BeautifulSoup, html_text: str) -> dict[str, str]:
    title = ""
    act = soup.find(id="activity-name")
    if act:
        title = re.sub(r"\s+", " ", act.get_text(" ", strip=True)).strip()
    if not title:
        title = _meta_content(soup, "og:title", "twitter:title")
    if not title:
        m = re.search(r"var\s+msg_title\s*=\s*(['\"])(.*?)\1", html_text)
        if m:
            title = html_lib.unescape(m.group(2)).strip()

    nickname = ""
    js_name = soup.find(id="js_name")
    if js_name:
        nickname = re.sub(r"\s+", " ", js_name.get_text(" ", strip=True)).strip()
    if not nickname:
        m = re.search(r'var\s+nickname\s*=\s*htmlDecode\((["\'])(.*?)\1\)', html_text)
        if m:
            nickname = html_lib.unescape(m.group(2)).strip()

    author = ""
    js_author = soup.find(id="js_author_name")
    if js_author:
        author = re.sub(r"\s+", " ", js_author.get_text(" ", strip=True)).strip()
    if not author:
        author = _meta_content(soup, "author") or nickname

    published_at = ""
    m_ct = re.search(r'var\s+ct\s*=\s*["\']?(\d{10,13})["\']?', html_text)
    if m_ct:
        published_at = _normalize_date(m_ct.group(1))
    if not published_at:
        m_cr = re.search(r'create_time\s*[:=]\s*["\']?(\d{4}[-/]\d{1,2}[-/]\d{1,2})["\']?', html_text)
        if m_cr:
            published_at = _normalize_date(m_cr.group(1))

    return {
        "title": title,
        "nickname": nickname,
        "author": author,
        "published_at": published_at,
    }


def _extract_xueqiu_fallback_text(html_text: str) -> tuple[str, str]:
    m = re.search(r"window\.SNOWMAN_STATUS\s*=\s*(\{.*?\});", html_text, re.S)
    if not m:
        return "", ""
    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError:
        return "", ""
    title = str(data.get("title") or "").strip()
    text_html = str(data.get("text") or "").strip()
    return title, text_html


def _is_hidden_inner_tag(tag: Tag) -> bool:
    style = str(tag.get("style") or "")
    return bool(style and _DISPLAY_NONE_RE.search(style))


def _node_text_len(tag: Tag) -> int:
    return len(re.sub(r"\s+", "", tag.get_text()))


def _node_link_density(tag: Tag) -> float:
    total = _node_text_len(tag)
    if total == 0:
        return 1.0
    link_len = sum(len(re.sub(r"\s+", "", a.get_text())) for a in tag.find_all("a"))
    return min(1.0, link_len / total)


def _clean_noise_nodes(soup: BeautifulSoup) -> None:
    body = soup.body or soup
    total_len = max(1, _node_text_len(body))
    for comment in list(body.find_all(string=lambda s: isinstance(s, Comment))):
        comment.extract()
    for tag in list(body.find_all(list(_NOISE_TAGS))):
        if tag.parent is not None:
            tag.decompose()
    for tag in list(body.find_all(True)):
        if tag.parent is None or tag.name in {"html", "body", "main", "article"}:
            continue
        if tag.find(["article", "main"]) is not None:
            continue
        cls_id = " ".join(
            [
                " ".join(tag.get("class") or []),
                str(tag.get("id") or ""),
            ]
        ).strip()
        if cls_id and _NOISE_ATTR_RE.search(cls_id):
            tlen = _node_text_len(tag)
            if tlen < total_len * 0.6 and not (tlen > 800 and _node_link_density(tag) < 0.25):
                tag.decompose()


def _select_generic_root(soup: BeautifulSoup) -> Tag | None:
    best_semantic: tuple[float, Tag] | None = None
    for sel in _SEMANTIC_SELECTORS:
        for cand in soup.select(sel):
            tlen = _node_text_len(cand)
            if tlen < 40:
                continue
            score = tlen * (1.0 - 0.6 * _node_link_density(cand))
            if best_semantic is None or score > best_semantic[0]:
                best_semantic = (score, cand)
    if best_semantic is not None:
        return best_semantic[1]

    best: tuple[float, Tag] | None = None
    for cand in (soup.body or soup).find_all(["section", "div", "td"]):
        p_cnt = len(cand.find_all("p"))
        tlen = _node_text_len(cand)
        if tlen < 40:
            continue
        ld = _node_link_density(cand)
        if ld > 0.75:
            continue
        text = cand.get_text()
        punct = text.count("。") + text.count("，") + text.count(".") + text.count(",")
        score = (tlen + p_cnt * 60 + punct * 10) * (1.0 - 0.7 * ld)
        if best is None or score > best[0]:
            best = (score, cand)
    return best[1] if best is not None else soup.body


class _MarkdownConverter:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self.image_count = 0
        self.table_count = 0

    def _resolve_img_src(self, tag: Tag) -> str | None:
        for attr in ("data-src", "data-original", "data-actualsrc", "src"):
            raw = str(tag.get(attr) or "").strip()
            if not raw:
                continue
            low = raw.lower()
            if low.startswith(("data:", "javascript:", "about:")):
                continue
            resolved = urljoin(self.base_url, raw)
            if urlsplit(resolved).scheme.lower() in {"http", "https"}:
                return resolved
        return None

    @staticmethod
    def _is_tracking_pixel(tag: Tag) -> bool:
        for dim in ("width", "height"):
            val = str(tag.get(dim) or "").strip().lower().replace("px", "")
            if val.isdigit() and int(val) <= 2:
                return True
        return False

    def _render_img(self, tag: Tag) -> str:
        if self._is_tracking_pixel(tag):
            return ""
        src = self._resolve_img_src(tag)
        if not src:
            return ""
        alt = re.sub(r"\s+", " ", str(tag.get("alt") or "")).strip()
        alt = alt.replace("[", r"\[").replace("]", r"\]")
        self.image_count += 1
        return f"![{alt}]({src})"

    @staticmethod
    def _wrap_emphasis(inner: str, marker: str) -> str:
        if not inner:
            return ""
        m = re.match(r"^(\s*)(.*?)(\s*)$", inner, re.S)
        if not m:
            return inner
        lead, core, trail = m.groups()
        if not core:
            return inner
        if marker == "**" and core.startswith("**") and core.endswith("**") and len(core) > 4:
            return f"{lead}{core}{trail}"
        if marker == "*" and core.startswith("*") and core.endswith("*") and len(core) > 2:
            return f"{lead}{core}{trail}"
        return f"{lead}{marker}{core}{marker}{trail}"

    def _render_inline(self, node: Tag | NavigableString) -> str:
        if isinstance(node, Comment):
            return ""
        if isinstance(node, NavigableString):
            return re.sub(r"[ \t\r\n]+", " ", str(node))
        if not isinstance(node, Tag):
            return ""
        t = node.name.lower()
        if t in _SKIP_INNER_TAGS or _is_hidden_inner_tag(node):
            return ""
        if t == "br":
            return "\n"
        if t == "img":
            img_md = self._render_img(node)
            return f"\n\n{img_md}\n\n" if img_md else ""
        if t == "code":
            txt = node.get_text()
            if not txt:
                return ""
            fence = "``" if "`" in txt else "`"
            return f"{fence}{txt}{fence}"
        if t in {"strong", "b"}:
            inner = "".join(self._render_inline(c) for c in node.children)
            if "\n\n![" in inner:
                return inner
            return self._wrap_emphasis(inner, "**")
        if t in {"em", "i"}:
            inner = "".join(self._render_inline(c) for c in node.children)
            if "\n\n![" in inner:
                return inner
            return self._wrap_emphasis(inner, "*")
        if t == "a":
            href_raw = str(node.get("href") or "").strip()
            inner = "".join(self._render_inline(c) for c in node.children)
            inner_clean = re.sub(r"[ \t]+", " ", inner).strip()
            if not href_raw or href_raw.startswith("#") or href_raw.lower().startswith("javascript:"):
                return inner
            abs_href = urljoin(self.base_url, href_raw)
            if urlsplit(abs_href).scheme.lower() not in {"http", "https", "mailto"}:
                return inner
            if not inner_clean:
                return ""
            if inner_clean.startswith("![") and inner_clean.endswith(")"):
                return inner_clean
            return f"[{inner_clean}]({abs_href})"
        return "".join(self._render_inline(c) for c in node.children)

    def _render_cell(self, cell: Tag) -> str:
        parts: list[str] = []
        for child in cell.children:
            if isinstance(child, Comment):
                continue
            if isinstance(child, NavigableString):
                parts.append(str(child))
            elif isinstance(child, Tag):
                if child.name.lower() in _SKIP_INNER_TAGS or _is_hidden_inner_tag(child):
                    continue
                if child.name.lower() == "br":
                    parts.append(" ")
                else:
                    parts.append(self._render_inline(child))
        text = "".join(parts)
        text = re.sub(r"\s+", " ", text).strip()
        return text.replace("|", r"\|")

    def _render_table(self, table: Tag) -> str:
        rows: list[list[str]] = []
        for tr in table.find_all("tr"):
            # Skip rows belonging to nested sub-tables
            parent_table = tr.find_parent("table")
            if parent_table is not table:
                continue
            cells = tr.find_all(["th", "td"], recursive=False)
            if not cells:
                continue
            rendered = [self._render_cell(c) for c in cells]
            if any(c for c in rendered):
                rows.append(rendered)
        if not rows:
            return ""
        max_cols = max(len(r) for r in rows)
        if max_cols == 0:
            return ""
        padded = [r + [""] * (max_cols - len(r)) for r in rows]
        lines = [
            "| " + " | ".join(padded[0]) + " |",
            "| " + " | ".join(["---"] * max_cols) + " |",
        ]
        for row in padded[1:]:
            lines.append("| " + " | ".join(row) + " |")
        self.table_count += 1
        return "\n".join(lines)

    def _render_list(self, list_tag: Tag, *, ordered: bool, depth: int) -> str:
        indent = "  " * depth
        lines: list[str] = []
        idx = 1
        for child in list_tag.find_all("li", recursive=False):
            if _is_hidden_inner_tag(child):
                continue
            inline_buf: list[str] = []
            nested_blocks: list[str] = []
            for sub in child.children:
                if isinstance(sub, Tag) and sub.name.lower() in {"ul", "ol"}:
                    nested_blocks.append(
                        self._render_list(sub, ordered=(sub.name.lower() == "ol"), depth=depth + 1)
                    )
                elif isinstance(sub, Tag) and sub.name.lower() in {"p", "div", "section"}:
                    txt = self._render_inline(sub).strip()
                    if txt:
                        inline_buf.append(txt)
                else:
                    inline_buf.append(self._render_inline(sub))
            item_text = re.sub(r"[ \t]+", " ", " ".join(inline_buf)).strip()
            item_text = re.sub(r"\n{2,}", "\n", item_text)
            bullet = f"{idx}." if ordered else "-"
            if item_text:
                text_lines = item_text.splitlines()
                lines.append(f"{indent}{bullet} {text_lines[0]}")
                for extra in text_lines[1:]:
                    lines.append(f"{indent}  {extra}")
                idx += 1
            for nb in nested_blocks:
                if nb:
                    lines.append(nb)
        return "\n".join(lines)

    def _render_pre(self, pre_tag: Tag) -> str:
        code_el = pre_tag.find("code")
        lang = ""
        if code_el:
            classes = code_el.get("class") or []
            for cls in classes:
                m = re.match(r"^(?:language|lang)-([A-Za-z0-9_+#-]+)$", str(cls))
                if m:
                    lang = m.group(1)
                    break
            raw = code_el.get_text()
        else:
            raw = pre_tag.get_text()
        raw = raw.rstrip("\n")
        fence = "````" if "```" in raw else "```"
        return f"{fence}{lang}\n{raw}\n{fence}"

    def _flush_inline_buf(self, buf: list[str], out: list[str]) -> None:
        if not buf:
            return
        raw = "".join(buf)
        buf.clear()
        for part in re.split(r"\n{2,}", raw):
            lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in part.splitlines()]
            cleaned = "\n".join(ln for ln in lines if ln).strip()
            if cleaned:
                out.append(cleaned)

    def _render_blocks(self, container: Tag, *, is_root: bool = False) -> list[str]:
        out: list[str] = []
        inline_buf: list[str] = []

        for child in container.children:
            if isinstance(child, Comment):
                continue
            if isinstance(child, NavigableString):
                txt = str(child)
                if txt.strip():
                    inline_buf.append(txt)
                continue
            if not isinstance(child, Tag):
                continue
            t = child.name.lower()
            if t in _SKIP_INNER_TAGS:
                continue
            if not is_root and _is_hidden_inner_tag(child):
                continue

            if t in {"h1", "h2", "h3", "h4", "h5", "h6"}:
                self._flush_inline_buf(inline_buf, out)
                heading_txt = re.sub(r"\s+", " ", child.get_text(" ", strip=True)).strip()
                if heading_txt:
                    level = int(t[1])
                    out.append(f"{'#' * level} {heading_txt}")
                for img_el in child.find_all("img"):
                    if not _is_hidden_inner_tag(img_el):
                        img_md = self._render_img(img_el)
                        if img_md:
                            out.append(img_md)
                continue
            if t == "hr":
                self._flush_inline_buf(inline_buf, out)
                out.append("---")
                continue
            if t == "pre":
                self._flush_inline_buf(inline_buf, out)
                out.append(self._render_pre(child))
                continue
            if t == "table":
                self._flush_inline_buf(inline_buf, out)
                tbl = self._render_table(child)
                if tbl:
                    out.append(tbl)
                continue
            if t == "blockquote":
                self._flush_inline_buf(inline_buf, out)
                sub_blocks = self._render_blocks(child)
                if sub_blocks:
                    joined = "\n\n".join(sub_blocks)
                    quoted = "\n".join(f"> {ln}" if ln else ">" for ln in joined.splitlines())
                    out.append(quoted)
                continue
            if t in {"ul", "ol"}:
                self._flush_inline_buf(inline_buf, out)
                lst = self._render_list(child, ordered=(t == "ol"), depth=0)
                if lst:
                    out.append(lst)
                continue
            if t == "img":
                self._flush_inline_buf(inline_buf, out)
                img_md = self._render_img(child)
                if img_md:
                    out.append(img_md)
                continue
            if t == "p":
                self._flush_inline_buf(inline_buf, out)
                inline_md = self._render_inline(child)
                self._flush_inline_buf([inline_md], out)
                continue
            if t in _BLOCK_TAGS:
                self._flush_inline_buf(inline_buf, out)
                out.extend(self._render_blocks(child))
                continue

            inline_buf.append(self._render_inline(child))

        self._flush_inline_buf(inline_buf, out)
        return out

    def convert(self, root: Tag) -> str:
        blocks = self._render_blocks(root, is_root=True)
        text = "\n\n".join(b for b in blocks if b.strip())
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        return text


def _build_frontmatter(
    *,
    title: str,
    author: str = "",
    published_at: str = "",
    site_label: str = "",
    source_url: str = "",
) -> str:
    lines = ["---"]
    lines.append(f"title: {json.dumps(title, ensure_ascii=False)}")
    if author:
        lines.append(f"author: {json.dumps(author, ensure_ascii=False)}")
    if published_at:
        lines.append(f"date: {json.dumps(published_at, ensure_ascii=False)}")
    if site_label:
        lines.append(f"site: {json.dumps(site_label, ensure_ascii=False)}")
    if source_url:
        lines.append(f"source: {json.dumps(source_url, ensure_ascii=False)}")
    lines.append("---")
    return "\n".join(lines)


def _format_source_quote(
    *,
    site_label: str,
    author: str,
    published_at: str,
    source_url: str,
) -> str:
    parts: list[str] = []
    if site_label:
        parts.append(f"**来源**：{site_label}")
    if author and author not in site_label:
        parts.append(f"**作者**：{author}")
    if published_at:
        parts.append(f"**发布**：{published_at}")
    if source_url:
        parts.append(f"**原文**：[查看原文]({source_url})")
    return "> " + " · ".join(parts) if parts else ""


def _strip_duplicate_leading_h1(body_md: str, title: str) -> str:
    m = re.match(r"^[ \t]*#[ \t]+(.+?)[ \t]*#*[ \t]*(?:\n+|$)", body_md)
    if not m:
        return body_md
    lead = re.sub(r"\s+", " ", m.group(1)).strip()
    target = re.sub(r"\s+", " ", title).strip()
    if lead and target and lead.lower() == target.lower():
        return body_md[m.end() :].lstrip()
    return body_md


def _wrap_article_markdown(
    *,
    title: str,
    body_md: str,
    source_url: str,
    site_label: str = "",
    author: str = "",
    published_at: str = "",
) -> str:
    clean_body = _strip_duplicate_leading_h1(body_md.strip(), title)
    fm = _build_frontmatter(
        title=title,
        author=author,
        published_at=published_at,
        site_label=site_label,
        source_url=source_url,
    )
    quote = _format_source_quote(
        site_label=site_label,
        author=author,
        published_at=published_at,
        source_url=source_url,
    )
    parts = [fm, f"# {title}"]
    if quote:
        parts.append(quote)
    if clean_body:
        parts.append(clean_body)
    return "\n\n".join(parts).strip() + "\n"


def _plain_text_to_markdown(text: str) -> str:
    paragraphs = [ln.strip() for ln in (text or "").replace("\r\n", "\n").split("\n")]
    return "\n\n".join(p for p in paragraphs if p)


def _clean_page_title(raw_title: str, site_name: str = "") -> str:
    t = re.sub(r"\s+", " ", raw_title or "").strip()
    if not t:
        return ""
    if site_name:
        for sep in (" - ", " — ", " – ", " | ", " _ ", " · "):
            suffix = f"{sep}{site_name}"
            if t.lower().endswith(suffix.lower()) and len(t) > len(suffix) + 2:
                return t[: -len(suffix)].strip()
    stripped = _TRAILING_SITE_RE.sub("", t).strip()
    return stripped if len(stripped) >= 4 else t


def extract_html_to_article(
    html_text: str,
    *,
    url: str,
    title_override: str = "",
) -> dict[str, Any]:
    """Extract clean article Markdown and metadata from raw HTML."""
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    try:
        soup = BeautifulSoup(html_text or "", "lxml")
    except Exception:
        soup = BeautifulSoup(html_text or "", "html.parser")

    is_wechat = _host_matches(host, "mp.weixin.qq.com")
    site_kind = "generic"
    site_label = host
    author = ""
    published_at = ""
    title = ""
    root: Tag | None = None
    body_md = ""
    image_count = 0
    table_count = 0

    if is_wechat:
        site_kind = "wechat_mp"
        js_content = soup.find(id="js_content")
        if js_content is None:
            plain_check = html_text or ""
            if any(marker in plain_check for marker in _WECHAT_CAPTCHA_MARKERS):
                raise InvalidDocumentError(
                    "微信公众号触发了安全验证，无法自动抓取。请在浏览器打开文章后手动复制正文，或另存为 HTML 文件后上传到收件箱。"
                )
            if any(marker in plain_check for marker in _WECHAT_DELETED_MARKERS):
                raise InvalidDocumentError("该微信公众号文章已被删除或无法查看，无法抓取。")
            raise InvalidDocumentError(
                "未能识别到公众号正文容器（#js_content），请在浏览器打开文章后手动复制正文或上传 HTML。"
            )
        wx_meta = _extract_wechat_metadata(soup, html_text)
        title = wx_meta["title"]
        nickname = wx_meta["nickname"]
        author = wx_meta["author"]
        published_at = wx_meta["published_at"]
        site_label = f"微信公众号 · {nickname}" if nickname else "微信公众号"
        root = js_content
    else:
        ld = _parse_json_ld(soup)
        og_site = _meta_content(soup, "og:site_name", "application-name")
        og_title = _meta_content(soup, "og:title", "twitter:title")
        author = _meta_content(soup, "author", "article:author") or ld.get("author", "")
        published_at = _normalize_date(
            _meta_content(soup, "article:published_time", "pubdate", "publishdate", "date")
        ) or ld.get("published_at", "")
        if not published_at:
            time_tag = soup.find("time", attrs={"datetime": True})
            if time_tag:
                published_at = _normalize_date(time_tag.get("datetime"))
        site_label = og_site or ld.get("site_name") or host

        # Known site selectors
        for domains, skind, slabel, selectors in _KNOWN_SITE_SELECTORS:
            if any(_host_matches(host, d) for d in domains):
                site_kind = skind
                if not og_site:
                    site_label = slabel
                for sel in selectors:
                    found = soup.select_one(sel)
                    if found and _node_text_len(found) >= 20:
                        root = found
                        break
                if site_kind == "xueqiu" and root is None:
                    xq_title, xq_html = _extract_xueqiu_fallback_text(html_text)
                    if xq_html:
                        if not title and xq_title:
                            title = xq_title
                        root = BeautifulSoup(f"<div>{xq_html}</div>", "html.parser").div
                break

        raw_h1 = ""
        h1_tag = (root.find("h1") if root else None) or soup.find("h1")
        if h1_tag:
            raw_h1 = re.sub(r"\s+", " ", h1_tag.get_text(" ", strip=True)).strip()
        raw_html_title = ""
        if soup.title and soup.title.string:
            raw_html_title = soup.title.string.strip()

        title = (
            title
            or raw_h1
            or ld.get("title", "")
            or og_title
            or _clean_page_title(raw_html_title, site_name=og_site or ld.get("site_name", ""))
        )

        if root is None:
            _clean_noise_nodes(soup)
            root = _select_generic_root(soup)
        else:
            for tag in list(root.find_all(list(_NOISE_TAGS))):
                if tag.parent is not None:
                    tag.decompose()

    if root is not None:
        conv = _MarkdownConverter(url)
        body_md = conv.convert(root)
        image_count = conv.image_count
        table_count = conv.table_count

    plain_len = len(re.sub(r"\s+", "", body_md))
    if not is_wechat and plain_len < 120:
        ld_body = _parse_json_ld(soup).get("articleBody", "")
        if not ld_body:
            # Re-parse raw html for JSON-LD if _clean_noise_nodes removed script tags
            try:
                raw_soup = BeautifulSoup(html_text or "", "lxml")
            except Exception:
                raw_soup = BeautifulSoup(html_text or "", "html.parser")
            ld_data = _parse_json_ld(raw_soup)
            ld_body = str(ld_data.get("articleBody") or "").strip()
            if not author and ld_data.get("author"):
                author = str(ld_data["author"]).strip()
            if not published_at and ld_data.get("published_at"):
                published_at = str(ld_data["published_at"]).strip()
            if not title and ld_data.get("title"):
                title = str(ld_data["title"]).strip()
        if ld_body and len(re.sub(r"\s+", "", ld_body)) >= 40:
            body_md = _plain_text_to_markdown(ld_body)
            plain_len = len(re.sub(r"\s+", "", body_md))

    if plain_len < 40:
        raise InvalidDocumentError(
            "未能从该网址提取到足够的正文内容（可能是动态渲染 SPA 页面或需要登录），请手动复制正文或上传 HTML/PDF。"
        )

    final_title = (title_override or "").strip() or title or (Path(unquote(parsed.path)).stem.strip() or host)
    final_title = final_title[:160]
    full_md = _wrap_article_markdown(
        title=final_title,
        body_md=body_md,
        source_url=url,
        site_label=site_label,
        author=author,
        published_at=published_at,
    )
    return {
        "markdown": full_md,
        "title": final_title,
        "source_hint": f"{site_label} · {url}" if site_label else url,
        "site_kind": site_kind,
        "site_label": site_label,
        "author": author,
        "published_at": published_at,
        "char_count": plain_len,
        "image_count": image_count,
        "table_count": table_count,
    }


async def fetch_and_extract_url(
    raw_url: str,
    *,
    settings: Settings,
    title_override: str = "",
    source_hint_override: str = "",
    parse_mode: str = "auto",
    transport: httpx.AsyncBaseTransport | None = None,
    mineru_transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Fetch a URL and extract clean Markdown plus structured inbox metadata."""
    raw_bytes, content_type, final_url, canonical_url = await fetch_url_bytes(
        raw_url,
        max_bytes=settings.inbox_max_content_bytes,
        transport=transport,
    )
    ct_lower = (content_type or "").lower()
    parsed = urlsplit(final_url)
    host = (parsed.hostname or "").lower()
    url_filename = Path(unquote(parsed.path)).name or "document"
    title_clean = (title_override or "").strip()
    hint_clean = (source_hint_override or "").strip()

    # 1. Direct PDF URL
    if "application/pdf" in ct_lower or is_pdf_bytes(raw_bytes):
        pdf_name = url_filename if url_filename.lower().endswith(".pdf") else f"{url_filename}.pdf"
        res = await asyncio.to_thread(
            extract_pdf_bytes_to_markdown,
            raw_bytes,
            filename=pdf_name,
            settings=settings,
            parse_mode=parse_mode,
            mineru_transport=mineru_transport,
        )
        final_title = (title_clean or res["title"] or host)[:160]
        full_md = _wrap_article_markdown(
            title=final_title,
            body_md=res["markdown"],
            source_url=final_url,
            site_label=host or "远程 PDF",
        )
        src_hint = hint_clean or f"远程 PDF · {res['source_hint_suffix']} · {final_url}"
        return {
            "markdown": full_md,
            "title": final_title,
            "source_hint": src_hint,
            "canonical_url": canonical_url,
            "final_url": final_url,
            "ingest_meta": {
                "source_url": final_url,
                "canonical_url": canonical_url,
                "site_kind": "pdf",
                "site_label": host or "远程 PDF",
                "author": "",
                "published_at": "",
                "fetch_engine": "http_pdf",
                "pdf_engine": res["engine"],
                "pdf_page_count": res["page_count"],
                "char_count": res["chars"],
                "image_count": 0,
                "table_count": 0,
            },
        }

    # 2. Direct Markdown or plain text URL
    text_decoded = _decode_bytes_with_charset(raw_bytes, content_type)
    looks_html = (
        "text/html" in ct_lower
        or "application/xhtml+xml" in ct_lower
        or bool(_HTML_START_RE.match(text_decoded))
    )
    is_md_url = (
        "text/markdown" in ct_lower
        or "text/x-markdown" in ct_lower
        or (url_filename.lower().endswith((".md", ".markdown")) and not looks_html)
    )
    is_plain_text = "text/plain" in ct_lower and not looks_html
    if is_md_url or is_plain_text:
        if "\x00" in text_decoded[:4096]:
            raise InvalidDocumentError("检测到二进制内容，无法按文本抓取")
        body_clean = text_decoded.lstrip("\ufeff").strip()
        if not body_clean:
            raise InvalidDocumentError("目标链接内容为空")
        h1_match = re.match(r"^[ \t]*#[ \t]+(.+?)[ \t]*#*[ \t]*(?:\n|$)", body_clean)
        final_title = (
            title_clean
            or (h1_match.group(1).strip() if h1_match else "")
            or Path(url_filename).stem.strip()
            or host
        )[:160]
        full_md = _wrap_article_markdown(
            title=final_title,
            body_md=body_clean,
            source_url=final_url,
            site_label=host or "远程文档",
        )
        src_hint = hint_clean or f"{host} · {final_url}"
        return {
            "markdown": full_md,
            "title": final_title,
            "source_hint": src_hint,
            "canonical_url": canonical_url,
            "final_url": final_url,
            "ingest_meta": {
                "source_url": final_url,
                "canonical_url": canonical_url,
                "site_kind": "markdown" if is_md_url else "text",
                "site_label": host or "远程文档",
                "author": "",
                "published_at": "",
                "fetch_engine": "http_markdown" if is_md_url else "http_text",
                "char_count": len(re.sub(r"\s+", "", body_clean)),
                "image_count": 0,
                "table_count": 0,
            },
        }

    # 3. HTML article extraction
    if "\x00" in text_decoded[:4096]:
        raise InvalidDocumentError("目标链接返回了不支持的二进制内容")
    extracted = await asyncio.to_thread(
        extract_html_to_article,
        text_decoded,
        url=final_url,
        title_override=title_clean,
    )
    src_hint = hint_clean or extracted["source_hint"]
    return {
        "markdown": extracted["markdown"],
        "title": extracted["title"],
        "source_hint": src_hint,
        "canonical_url": canonical_url,
        "final_url": final_url,
        "ingest_meta": {
            "source_url": final_url,
            "canonical_url": canonical_url,
            "site_kind": extracted["site_kind"],
            "site_label": extracted["site_label"],
            "author": extracted["author"],
            "published_at": extracted["published_at"],
            "fetch_engine": f"http_{extracted['site_kind']}",
            "char_count": extracted["char_count"],
            "image_count": extracted["image_count"],
            "table_count": extracted["table_count"],
        },
    }
