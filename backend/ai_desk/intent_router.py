"""Natural-language intent router for AI Desk home omnibox (general QA vs precise/broad research)."""

from __future__ import annotations

import re
from typing import Any

from .config import Settings
from .desk_radar import find_recent_matching_analysis, read_current_skill_versions
from .ir_materials_qa import (
    _match_code_in_text,
    detect_requested_periods,
    normalize_symbol_to_canonical,
)

FLOW_STEP_CATALOG: tuple[dict[str, str], ...] = (
    {
        "key": "prep",
        "label": "数据备料与原件",
        "desc": "bundle.json + 财报原文 + zg 索引（已有当日包毫秒复用）",
    },
    {
        "key": "3r",
        "label": "3R 框架与估值",
        "desc": "十年序列 + 护城河判卷 + 买入区间 / 卖出三线",
    },
    {
        "key": "risk",
        "label": "财报排雷（v2.0）",
        "desc": "Layer 0–2 造假排查 + 8 段量化红旗 + 偿债核查",
    },
    {
        "key": "teardown",
        "label": "财报拆解（v4.0）",
        "desc": "最新一期单季 / TTM 对照 + 五恒等式 + 电话会核验",
    },
    {
        "key": "l2_blind",
        "label": "L2 独立盲审（可选）",
        "desc": "年报 / 首次深度覆盖建议勾选；季报默认走 L0 自动门禁",
    },
    {
        "key": "auto_notify",
        "label": "完成后通知与待审入库",
        "desc": "L0 机械门跑完后通知你精读、追问与验收归档",
    },
)

_TEARDOWN_KW = ("拆解", "拆一下", "财报拆", "季报拆", "年报拆", "中报拆", "拆一拆", "拆财报", "teardown", "earnings")
_RISK_KW = ("排雷", "排险", "风险扫描", "造假", "雷不雷", "财务体检", "risk-scan", "risk scan")
_THREE_R_KW = ("3r", "护城河", "买入区间", "估值区间", "好公司", "值不值得投")
_FULL_KW = ("三件套", "全套", "完整分析", "全面分析", "全流程", "转入投研", "正式投研")
_BROAD_ACTION_KW = ("分析", "研究一下", "深度研究", "跑一遍", "做个分析", "看下这家", "帮我看", "挖一下", "覆盖")
_QA_ONLY_KW = ("巴菲特", "怎么看", "为什么", "库里", "笔记", "最近记了", "对比", "总结", "区别", "解释", "什么是", "请问", "查一下", "回购历史", "言行")


def _format_pi_model_label(settings: Settings | None = None, store: Any | None = None) -> str:
    prov = ""
    mod = ""
    if store is not None and hasattr(store, "get_pi_agent_config"):
        try:
            pi_cfg = store.get_pi_agent_config()
            if isinstance(pi_cfg, dict):
                prov = str(pi_cfg.get("provider") or "").strip()
                mod = str(pi_cfg.get("model") or "").strip()
        except Exception:
            pass
    if not prov and settings is not None:
        prov = str(settings.pi_provider or "").strip()
    if not mod and settings is not None:
        mod = str(settings.pi_model or "").strip()
    if prov and mod:
        return f"{prov}/{mod}"
    return mod or prov or "Pi Agent"


def recommend_engine_for_steps(
    selected_steps: list[str],
    *,
    settings: Settings | None = None,
    store: Any | None = None,
) -> tuple[str, str]:
    s = set(selected_steps)
    pi_label = _format_pi_model_label(settings, store)
    gd_enabled = True if settings is None else bool(settings.gemini_dock_enabled)
    if gd_enabled and s.intersection({"3r", "risk", "teardown"}):
        return (
            "hybrid",
            f"Pi Agent ({pi_label}) 负责数据准备，GeminiDock 负责实际分析（复用 Gemini 额度、不可变归档）",
        )
    if s.intersection({"3r", "risk", "teardown"}):
        return (
            "pi",
            f"全流程由隔离 Pi Agent（{pi_label}）执行",
        )
    return (
        "pi",
        f"纯数据备料，默认路由至隔离 Pi Agent（{pi_label}）",
    )


def _build_draft_plan(
    *,
    settings: Settings | None = None,
    store: Any | None = None,
    symbol: str,
    canonical_code: str,
    company_name: str,
    period: str,
    intent_kind: str,
    selected_steps: list[str],
) -> dict[str, Any]:
    sel_set = set(selected_steps)
    available = [
        {
            **item,
            "default_selected": item["key"] in sel_set,
        }
        for item in FLOW_STEP_CATALOG
    ]
    gd_enabled = True if settings is None else bool(settings.gemini_dock_enabled)
    pi_label = _format_pi_model_label(settings, store)
    engine, note = recommend_engine_for_steps(selected_steps, settings=settings, store=store)
    skill_versions = read_current_skill_versions(settings) if settings is not None else {}
    existing = (
        find_recent_matching_analysis(
            settings,
            store,
            canonical_code=canonical_code,
            company_name=company_name,
            period=period,
            steps=selected_steps,
        )
        if settings is not None
        else None
    )
    return {
        "symbol": symbol,
        "canonical_code": canonical_code,
        "company_name": company_name,
        "period": period,
        "intent_kind": intent_kind,
        "selected_steps": [item["key"] for item in FLOW_STEP_CATALOG if item["key"] in sel_set],
        "available_steps": available,
        "recommended_engine": engine,
        "available_engines": ["hybrid", "geminidock", "pi"] if gd_enabled else ["pi"],
        "gemini_dock_enabled": gd_enabled,
        "pi_model_label": pi_label,
        "engine_note": note,
        "skill_versions": skill_versions,
        "existing_analysis": existing,
    }


def classify_desk_intent(
    settings: Settings,
    *,
    text: str,
    extra_company: dict[str, Any] | None = None,
    store: Any | None = None,
) -> dict[str, Any]:
    """Classify natural-language omnibox input into general_qa / research_precise / research_broad."""
    query = (text or "").strip()
    low = query.lower()

    # Forced company handoff from VIC or earnings alert
    if extra_company and (extra_company.get("symbol") or extra_company.get("name")):
        raw_sym = str(extra_company.get("symbol") or "").strip()
        raw_name = str(extra_company.get("name") or raw_sym).strip()
        raw_period = str(extra_company.get("period") or "").strip()
        from_vic = bool(extra_company.get("from_vic", False))
        norm = normalize_symbol_to_canonical(raw_sym) if raw_sym else None
        if norm:
            canon, cli_sym, _mkt = norm
        else:
            hit = _match_code_in_text(settings, f"{raw_name} {raw_sym}", store=store)
            if hit:
                canon = hit[0]
                norm2 = normalize_symbol_to_canonical(canon)
                cli_sym = norm2[1] if norm2 else raw_sym
            else:
                canon = ""
                cli_sym = raw_sym
        if from_vic:
            selected = ["prep", "3r", "risk", "teardown", "auto_notify"]
            kind = "research_broad"
            intent_kind = "vic"
            reason = f"从 VIC 挖宝转入 {raw_name}，默认全选三件套（可按需增减环节）。"
        elif any(k in low for k in _TEARDOWN_KW) or (raw_period and "拆" in query):
            selected = ["prep", "teardown", "auto_notify"]
            kind = "research_precise"
            intent_kind = "precise"
            reason = f"已锁定 {raw_name} {raw_period or '最新一期'} 财报拆解（默认仅跑单件）。"
        else:
            selected = ["prep", "3r", "risk", "teardown", "auto_notify"]
            kind = "research_broad"
            intent_kind = "broad"
            reason = f"已识别为 {raw_name} 深度研究，默认选中完整三件套，可自由增减环节。"
        return {
            "kind": kind,
            "query": query,
            "reason": reason,
            "draft_plan": _build_draft_plan(
                settings=settings,
                store=store,
                symbol=cli_sym or raw_name,
                canonical_code=canon,
                company_name=raw_name,
                period=raw_period,
                intent_kind=intent_kind,
                selected_steps=selected,
            ),
        }

    if not query:
        return {"kind": "general_qa", "query": "", "reason": "空输入默认对话模式。", "draft_plan": None}

    wants_full = any(k in low for k in _FULL_KW)
    wants_tear = any(k in low for k in _TEARDOWN_KW) or ("最新一期财报" in query) or ("财报" in query and "拆" in query)
    wants_risk = any(k in low for k in _RISK_KW)
    wants_3r = any(k in low for k in _THREE_R_KW)
    wants_broad = any(k in low for k in _BROAD_ACTION_KW)
    looks_qa_only = any(k in low for k in _QA_ONLY_KW) or query.endswith(("?", "？", "吗", "呢"))

    matched = _match_code_in_text(settings, query, store=store)
    # Also check bare uppercase ticker like "FICO" or "SPGI" when paired with research action words
    if not matched and (wants_full or wants_tear or wants_risk or wants_3r or wants_broad):
        m_tk = re.search(r"\b([A-Z]{2,5})\b", query)
        if m_tk:
            norm = normalize_symbol_to_canonical(m_tk.group(1))
            if norm:
                matched = (norm[0], norm[1])

    has_specific_task = wants_full or wants_tear or wants_risk or wants_3r

    # Explicit non-research or question with no specific workflow command -> direct QA overlay
    if not matched:
        return {
            "kind": "general_qa",
            "query": query,
            "reason": "未指定具体投研流程标的，直接进入沉浸式双库问答。",
            "draft_plan": None,
        }

    if looks_qa_only and not (wants_full or wants_tear or wants_risk):
        # e.g., "巴菲特怎么看苹果的资本配置与回购？"
        return {
            "kind": "general_qa",
            "query": query,
            "reason": "识别为知识库/思想对照提问，直接进入沉浸式问答（无需启动投研流水线）。",
            "draft_plan": None,
        }

    if not has_specific_task and not wants_broad:
        return {
            "kind": "general_qa",
            "query": query,
            "reason": "识别为常规咨询，直接进入沉浸式问答。",
            "draft_plan": None,
        }

    canon, display_name = matched
    norm = normalize_symbol_to_canonical(canon)
    cli_sym = norm[1] if norm else canon
    short_name = re.sub(r"\s*\([^)]+\)\s*$", "", display_name).strip() or display_name
    req_periods = detect_requested_periods(query)
    period = str(req_periods.get("period_tag") or "")
    if not period and "最新" in query:
        period = "最新一期"

    if wants_full:
        selected = ["prep", "3r", "risk", "teardown", "auto_notify"]
        return {
            "kind": "research_broad",
            "query": query,
            "reason": f"识别为「{short_name}」完整三件套请求，确认后启动。",
            "draft_plan": _build_draft_plan(
                settings=settings,
                store=store,
                symbol=cli_sym,
                canonical_code=canon,
                company_name=short_name,
                period=period,
                intent_kind="broad",
                selected_steps=selected,
            ),
        }

    if wants_tear or wants_risk or wants_3r:
        selected = ["prep"]
        if wants_3r:
            selected.append("3r")
        if wants_risk:
            selected.append("risk")
        if wants_tear:
            selected.append("teardown")
        selected.append("auto_notify")
        return {
            "kind": "research_precise",
            "query": query,
            "reason": f"指令明确：已为「{short_name}」默认选中对应环节，可一键确认或微调。",
            "draft_plan": _build_draft_plan(
                settings=settings,
                store=store,
                symbol=cli_sym,
                canonical_code=canon,
                company_name=short_name,
                period=period,
                intent_kind="precise",
                selected_steps=selected,
            ),
        }

    # Broad company analysis ("我要分析腾讯这家公司") -> default full 3-piece configurable card
    selected = ["prep", "3r", "risk", "teardown", "auto_notify"]
    return {
        "kind": "research_broad",
        "query": query,
        "reason": f"指令较宽泛：已展开「{short_name}」可配置流程并默认选中三件套，确认前不消耗算力。",
        "draft_plan": _build_draft_plan(
            settings=settings,
            store=store,
            symbol=cli_sym,
            canonical_code=canon,
            company_name=short_name,
            period=period,
            intent_kind="broad",
            selected_steps=selected,
        ),
    }
