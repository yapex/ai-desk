"""Runtime configuration, LLM provider catalog, and default local Wiki discovery for AI Desk."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8785
DEFAULT_AI_MODE = "pi"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_T3_PROVIDER = "antigravity"
DEFAULT_T3_MODEL = "gemini-4-hydrogen"
DEFAULT_GEMINI_DOCK_URL = "http://127.0.0.1:8790"
DEFAULT_GEMINI_DOCK_APP_ID = "ai_desk"
DEFAULT_GEMINI_DOCK_LANE = os.environ.get("AI_DESK_GEMINI_DOCK_LANE", "wiki_desk").strip() or "wiki_desk"
DEFAULT_MINERU_SERVICE_URL = "http://127.0.0.1:8792"
DEFAULT_MAGPIE_BASE_URL = "http://127.0.0.1:3425/v1"
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434/v1"
DEFAULT_PROD_VAULT_PATH = "/Users/Shared/workspace/yapex_ob"
DEFAULT_PI_PROVIDER = "google-ai-ultra"
DEFAULT_PI_MODEL = "gemini-helium"
DEFAULT_PI_THINKING = "xhigh"
DEFAULT_PI_FALLBACK_PROVIDER = "magpie"
DEFAULT_PI_FALLBACK_MODEL = "google/models/gemini-4-helium"
DEFAULT_PI_API_STYLE = "openai-completions"

PI_API_STYLES: tuple[str, ...] = (
    "openai-completions",
    "openai-responses",
    "anthropic-messages",
    "google-generative-ai",
)

PI_PROVIDER_ENV_KEYS: dict[str, tuple[str, ...]] = {
    "google": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "openai": ("OPENAI_API_KEY",),
    "deepseek": ("DEEPSEEK_API_KEY",),
    "openrouter": ("OPENROUTER_API_KEY",),
    "xai": ("XAI_API_KEY",),
    "groq": ("GROQ_API_KEY",),
}


def _env(ai_key: str, legacy_key: str | None = None, default: str = "") -> str:
    """Read AI_DESK_* env var first, falling back to legacy WIKI_DESK_* var."""
    if ai_key in os.environ:
        return os.environ[ai_key]
    if legacy_key and legacy_key in os.environ:
        return os.environ[legacy_key]
    return default


def _env_opt(ai_key: str, legacy_key: str | None = None) -> str | None:
    """Like _env, but distinguishes unset (None) from explicit empty string."""
    if ai_key in os.environ:
        return os.environ[ai_key]
    if legacy_key and legacy_key in os.environ:
        return os.environ[legacy_key]
    return None


def _env_bool(ai_key: str, legacy_key: str | None = None, default: bool = True) -> bool:
    raw = _env_opt(ai_key, legacy_key)
    if raw is None or not raw.strip():
        return default
    val = raw.strip().lower()
    if val in ("0", "false", "no", "off", "disabled"):
        return False
    if val in ("1", "true", "yes", "on", "enabled"):
        return True
    return default


def _default_mineru_service_url() -> str:
    explicit = (
        _env("AI_DESK_MINERU_URL", "WIKI_DESK_MINERU_URL").strip()
        or os.environ.get("MINERU_SERVICE_URL", "").strip()
    )
    if explicit:
        return explicit.rstrip("/")
    flag = os.environ.get("MINERU_SERVICE_ENABLED", "").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return ""
    if "PYTEST_CURRENT_TEST" in os.environ and flag not in ("1", "true", "yes", "on"):
        return ""
    return DEFAULT_MINERU_SERVICE_URL


GEMINI_MODEL_OPTIONS: list[dict[str, str]] = [
    {"id": "gemini-2.5-flash", "label": "Gemini 2.5 Flash（快）"},
    {"id": "gemini-2.5-pro", "label": "Gemini 2.5 Pro（深度）"},
    {"id": "gemini-2.5-flash-lite", "label": "Gemini 2.5 Flash Lite（极速）"},
    {"id": "gemini-3-flash-preview", "label": "Gemini 3 Flash Preview"},
    {"id": "gemini-3.1-pro-preview", "label": "Gemini 3.1 Pro Preview"},
]

LLM_PROTOCOLS: tuple[str, ...] = ("pi", "gemini_dock", "openai_compatible", "anthropic", "gemini", "t3")
LLM_TASK_SLOTS: tuple[str, ...] = ("overview", "qa", "research", "writeback", "annotate")
WEB_RESEARCH_PROTOCOLS: tuple[str, ...] = ("gemini_dock", "pi", "gemini", "t3")
LLM_REASONING_EFFORTS: tuple[str, ...] = ("", "off", "none", "minimal", "low", "medium", "high", "xhigh", "max")
PI_THINKING_OPTIONS: tuple[str, ...] = ("", "off", "minimal", "low", "medium", "high", "xhigh", "max")

FILING_SCAN_MODES: tuple[str, ...] = ("sliding_window", "full_doc_on_open", "manual")
FILING_CATEGORIES: tuple[str, ...] = ("corroborate", "falsify", "drift", "risk")
DEFAULT_FILING_PREFS: dict[str, Any] = {
    "scan_mode": "sliding_window",
    "auto_prepass": True,
    "lookahead_pages": 5,
    "include_core_sections": True,
    "concurrency": 4,
    "max_annotations_per_page": 4,
    "min_page_chars": 60,
    "default_categories": ["corroborate", "falsify", "drift", "risk"],
}

DEFAULT_CURATOR_PREFS: dict[str, Any] = {
    "enabled": True,
    "mode": "inbox_review",
    "target_wiki_id": "yapex_ob",
    "min_messages": 2,
    "schedule_hint": "23:30",
}

DEFAULT_INVEST_SKILLS: tuple[str, ...] = (
    "invest-shared",
    "data-pipeline",
    "3r-framework",
    "risk-scan",
    "earnings-teardown",
)

DEFAULT_PI_AGENT_CONFIG: dict[str, Any] = {
    "provider": DEFAULT_PI_PROVIDER,
    "model": DEFAULT_PI_MODEL,
    "thinking": DEFAULT_PI_THINKING,
    "api_key": "",
    "base_url": "",
    "api_style": DEFAULT_PI_API_STYLE,
    "fallback_provider": DEFAULT_PI_FALLBACK_PROVIDER,
    "fallback_model": DEFAULT_PI_FALLBACK_MODEL,
    "auto_fallback": True,
    "skills": list(DEFAULT_INVEST_SKILLS),
    "read_only_tools_for_qa": True,
    "heartbeat_timeout_sec": 180,
}

_INVEST_SKILL_LABELS: dict[str, str] = {
    "invest-shared": "共享契约与字段字典",
    "data-pipeline": "三市场数据与原件备料",
    "3r-framework": "3R 护城河与估值清单",
    "risk-scan": "财报排雷与偿债核查",
    "earnings-teardown": "季报/年报拆解",
    "analysis-principles": "投资分析共通原则",
    "company-primary-sourcing": "一手材料与电话会溯源",
    "earnings-call-transcript": "财报电话会纪要",
    "retail-store-economics": "零售单店经济模型",
    "drawdown-triage": "历史回撤王子落难筛查",
    "portfolio-tracker": "长期跟踪清单与假设/价格线台账（portfolio-tracker）",
    "llm-wiki": "原生 LLM Wiki 引擎（llm-wiki）",
}

LLM_PROVIDER_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "pi",
        "label": "专属 Pi Agent（本机隔离）",
        "protocol": "pi",
        "base_url": "",
        "default_provider": DEFAULT_PI_PROVIDER,
        "default_model": DEFAULT_PI_MODEL,
        "reasoning_effort": DEFAULT_PI_THINKING,
        "requires_api_key": False,
        "suggested_models": [
            "gemini-helium",
            "gemini-4-neon",
            "gemini-4-hydrogen",
            "gemini-4-carbon",
            "group/routine",
            "group/senior",
        ],
        "hint": "调用 AI Desk 专属隔离 Pi Agent（独立会话与 Skill 白名单，支持 Google AI Ultra 与 Magpie 自动降级）",
    },
    {
        "id": "gemini_dock",
        "label": "GeminiDock（本机 Gemini.app 免配）",
        "protocol": "gemini_dock",
        "base_url": "",
        "default_model": "gemini-app-current",
        "requires_api_key": False,
        "suggested_models": ["gemini-app-current", "Hydrogen"],
        "hint": "经本机 geminidockd 控制面（127.0.0.1:8790）调用 Gemini.app，P0 交互泳道防串台、零 API 费",
    },
    {
        "id": "magpie",
        "label": "Magpie（本机高速网关·免Key）",
        "protocol": "openai_compatible",
        "base_url": "http://127.0.0.1:3425/v1",
        "default_model": "tokenhub/hy4-flash",
        "requires_api_key": False,
        "reasoning_effort": "none",
        "suggested_models": [
            "tokenhub/hy4-flash",
            "deepseek/deepseek-flash",
            "group/routine",
            "auto/deepseek-flash",
            "zhipu/glm-5.3-flash",
            "zhipu/glm-5.4",
        ],
        "hint": "本机 3425 端口免 Key 流式网关，关闭思考可实现极速首字响应",
    },
    {
        "id": "openai",
        "label": "OpenAI 官方",
        "protocol": "openai_compatible",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "requires_api_key": True,
        "suggested_models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1", "o3-mini"],
        "hint": "OpenAI Chat Completions 接口",
    },
    {
        "id": "anthropic",
        "label": "Anthropic Claude",
        "protocol": "anthropic",
        "base_url": "https://api.anthropic.com",
        "default_model": "claude-sonnet-4-20250514",
        "requires_api_key": True,
        "suggested_models": [
            "claude-sonnet-4-20250514",
            "claude-3-7-sonnet-latest",
            "claude-3-5-haiku-latest",
        ],
        "hint": "原生 Anthropic Messages 协议（x-api-key）",
    },
    {
        "id": "gemini",
        "label": "Google Gemini 原生",
        "protocol": "gemini",
        "base_url": DEFAULT_GEMINI_BASE_URL,
        "default_model": DEFAULT_GEMINI_MODEL,
        "requires_api_key": True,
        "suggested_models": [m["id"] for m in GEMINI_MODEL_OPTIONS],
        "hint": "Google Gemini SSE 流式直连",
    },
    {
        "id": "deepseek",
        "label": "DeepSeek",
        "protocol": "openai_compatible",
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "requires_api_key": True,
        "suggested_models": ["deepseek-chat", "deepseek-reasoner"],
        "hint": "DeepSeek V3 / R1，适合长文精读与推理",
    },
    {
        "id": "openrouter",
        "label": "OpenRouter",
        "protocol": "openai_compatible",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "google/gemini-2.5-flash",
        "requires_api_key": True,
        "suggested_models": [
            "google/gemini-2.5-flash",
            "anthropic/claude-sonnet-4",
            "openai/gpt-4o-mini",
            "deepseek/deepseek-chat-v3-0324",
        ],
        "hint": "一个 Key 路由多家大模型",
    },
    {
        "id": "dashscope",
        "label": "通义千问 (DashScope)",
        "protocol": "openai_compatible",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "requires_api_key": True,
        "suggested_models": ["qwen-plus", "qwen-max", "qwen-turbo"],
        "hint": "阿里云百炼 OpenAI 兼容模式",
    },
    {
        "id": "moonshot",
        "label": "Kimi (Moonshot)",
        "protocol": "openai_compatible",
        "base_url": "https://api.moonshot.cn/v1",
        "default_model": "moonshot-v1-8k",
        "requires_api_key": True,
        "suggested_models": ["moonshot-v1-8k", "moonshot-v1-32k", "kimi-k2-0711-preview"],
        "hint": "Moonshot 长上下文对话模型",
    },
    {
        "id": "ollama",
        "label": "Ollama 本机模型",
        "protocol": "openai_compatible",
        "base_url": "http://127.0.0.1:11434/v1",
        "default_model": "qwen2.5:14b",
        "requires_api_key": False,
        "suggested_models": ["qwen2.5:14b", "llama3.3", "gemma3"],
        "hint": "本机局域网推理，无需 API Key",
    },
    {
        "id": "custom_openai",
        "label": "自定义兼容网关",
        "protocol": "openai_compatible",
        "base_url": "",
        "default_model": "",
        "requires_api_key": False,
        "suggested_models": [],
        "hint": "任意自建 vLLM / LiteLLM / OneAPI / NewAPI 等兼容端点",
    },
]


def default_t3_model_catalog() -> list[dict[str, Any]]:
    return [
        {
            "provider": "antigravity",
            "label": "Antigravity · Google Gemini（免配置）",
            "models": [
                {
                    "id": "gemini-4-hydrogen",
                    "label": "Gemini 4 Hydrogen（默认）",
                    "option_key": None,
                    "options": [],
                    "default_option": None,
                },
                {
                    "id": "gemini-4-neon",
                    "label": "Gemini 4 Neon",
                    "option_key": "thought_level",
                    "options": ["low", "medium", "high", "xhigh"],
                    "default_option": "high",
                },
                {
                    "id": "gemini-4-carbon",
                    "label": "Gemini 4 Carbon",
                    "option_key": None,
                    "options": [],
                    "default_option": None,
                },
                {
                    "id": "gemini-pro-orchestrator-neon",
                    "label": "Orchestrator (Neon)",
                    "option_key": None,
                    "options": [],
                    "default_option": None,
                },
                {
                    "id": "claude-sonnet-5-5",
                    "label": "Claude Sonnet 5.5",
                    "option_key": None,
                    "options": [],
                    "default_option": None,
                },
            ],
        },
        {
            "provider": "pi",
            "label": "Pi 路由组",
            "models": [
                {
                    "id": "magpie/group/routine",
                    "label": "routine · routing group",
                    "option_key": "thinking",
                    "options": ["high"],
                    "default_option": "high",
                },
                {
                    "id": "magpie/group/senior",
                    "label": "senior · routing group",
                    "option_key": "thinking",
                    "options": ["low", "high", "max"],
                    "default_option": "high",
                },
            ],
        },
    ]


def filter_supported_options(
    model_catalog: list[dict[str, Any]],
    provider: str | None,
    model: str | None,
    options: dict[str, str] | None,
) -> dict[str, str]:
    raw = {k: str(v) for k, v in (options or {}).items() if str(v).strip()}
    if not raw or not provider or not model:
        return raw
    for prov in model_catalog:
        if prov.get("provider") != provider:
            continue
        for mod in prov.get("models") or []:
            if mod.get("id") != model:
                continue
            allowed_key = mod.get("option_key")
            if not allowed_key:
                return {}
            allowed_vals = mod.get("options") or []
            return {
                k: v
                for k, v in raw.items()
                if k == allowed_key and (not allowed_vals or v in allowed_vals)
            }
    return raw


def load_t3_model_catalog() -> list[dict[str, Any]]:
    override_path = _env("AI_DESK_MODELS_FILE", "WIKI_DESK_MODELS_FILE").strip()
    if override_path:
        p = Path(os.path.expanduser(override_path))
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, list) and data:
                    return data
            except (OSError, json.JSONDecodeError):
                pass
    return default_t3_model_catalog()


def load_pi_model_catalog(
    auth_file: Path | None = None,
    *,
    include_magpie: bool = True,
) -> list[dict[str, Any]]:
    """Return available Pi Agent providers & models (OAuth, standard API providers, and local models.json)."""
    catalog: list[dict[str, Any]] = [
        {
            "provider": "google-ai-ultra",
            "label": "Google AI Ultra（OAuth 7天授权·可选）",
            "requires_api_key": False,
            "env_key": "",
            "models": [
                {"id": "gemini-helium", "label": "Gemini Helium（推荐极速）"},
                {"id": "gemini-4-neon", "label": "Gemini 4 Neon（强推理）"},
                {"id": "gemini-4-hydrogen", "label": "Gemini 4 Hydrogen"},
                {"id": "gemini-4-carbon", "label": "Gemini 4 Carbon"},
                {"id": "gemini-3.5-flash-lite", "label": "Gemini 3.5 Flash Lite"},
            ],
        },
        {
            "provider": "google",
            "label": "Google Gemini API（API Key / Ultra 赠额）",
            "requires_api_key": True,
            "env_key": "GEMINI_API_KEY",
            "models": [
                {"id": "gemini-2.5-pro", "label": "Gemini 2.5 Pro"},
                {"id": "gemini-2.5-flash", "label": "Gemini 2.5 Flash"},
                {"id": "gemini-2.5-flash-lite", "label": "Gemini 2.5 Flash Lite"},
            ],
        },
        {
            "provider": "anthropic",
            "label": "Anthropic Claude（API Key）",
            "requires_api_key": True,
            "env_key": "ANTHROPIC_API_KEY",
            "models": [
                {"id": "claude-sonnet-4-20250514", "label": "Claude Sonnet 4"},
                {"id": "claude-3-7-sonnet-latest", "label": "Claude 3.7 Sonnet"},
                {"id": "claude-3-5-haiku-latest", "label": "Claude 3.5 Haiku"},
            ],
        },
        {
            "provider": "openai",
            "label": "OpenAI（API Key）",
            "requires_api_key": True,
            "env_key": "OPENAI_API_KEY",
            "models": [
                {"id": "gpt-4.1", "label": "GPT-4.1"},
                {"id": "gpt-4o", "label": "GPT-4o"},
                {"id": "gpt-4o-mini", "label": "GPT-4o Mini"},
                {"id": "o3-mini", "label": "o3-mini"},
            ],
        },
        {
            "provider": "deepseek",
            "label": "DeepSeek（API Key）",
            "requires_api_key": True,
            "env_key": "DEEPSEEK_API_KEY",
            "models": [
                {"id": "deepseek-chat", "label": "DeepSeek Chat"},
                {"id": "deepseek-reasoner", "label": "DeepSeek Reasoner"},
            ],
        },
        {
            "provider": "openrouter",
            "label": "OpenRouter（多模型聚合 Key）",
            "requires_api_key": True,
            "env_key": "OPENROUTER_API_KEY",
            "models": [
                {"id": "google/gemini-2.5-pro", "label": "Gemini 2.5 Pro (OR)"},
                {"id": "anthropic/claude-sonnet-4", "label": "Claude Sonnet 4 (OR)"},
                {"id": "openai/gpt-4.1", "label": "GPT-4.1 (OR)"},
                {"id": "deepseek/deepseek-chat-v3-0324", "label": "DeepSeek V3 (OR)"},
            ],
        },
    ]
    seen_providers: set[str] = {c["provider"] for c in catalog}

    base_dir = Path(auth_file).parent if auth_file is not None else (Path.home() / ".pi" / "agent")
    models_json = base_dir / "models.json"
    loaded_magpie = False
    if models_json.is_file():
        try:
            raw = json.loads(models_json.read_text(encoding="utf-8"))
            provs = raw.get("providers") if isinstance(raw, dict) else {}
            if isinstance(provs, dict):
                for pname, pval in provs.items():
                    if not isinstance(pval, dict) or pname in seen_providers:
                        continue
                    if pname == "magpie" and not include_magpie:
                        continue
                    ms = [
                        {
                            "id": str(m.get("id")),
                            "label": str(m.get("name") or m.get("id")),
                        }
                        for m in (pval.get("models") or [])
                        if isinstance(m, dict) and m.get("id")
                    ]
                    if not ms:
                        continue
                    seen_providers.add(pname)
                    label = (
                        "Magpie（本机免Key路由组·可选）"
                        if pname == "magpie"
                        else pname
                    )
                    catalog.append(
                        {
                            "provider": pname,
                            "label": label,
                            "requires_api_key": False,
                            "env_key": "",
                            "models": ms,
                        }
                    )
                    if pname == "magpie":
                        loaded_magpie = True
        except (OSError, json.JSONDecodeError):
            pass

    if include_magpie and not loaded_magpie and "magpie" not in seen_providers:
        catalog.append(
            {
                "provider": "magpie",
                "label": "Magpie（本机免Key路由组·可选）",
                "requires_api_key": False,
                "env_key": "",
                "models": [
                    {"id": "google/models/gemini-4-helium", "label": "Gemini 4 Helium（Magpie）"},
                    {"id": "group/senior", "label": "group/senior（深度路由组）"},
                    {"id": "group/routine", "label": "group/routine（日常路由组）"},
                    {"id": "deepseek/deepseek-flash", "label": "DeepSeek Flash"},
                ],
            }
        )
    return catalog


def list_available_invest_skills(
    invest_skills_dir: Path,
    extra_dirs: list[Path] | tuple[Path, ...] | None = None,
) -> list[dict[str, str]]:
    """Scan local invest-skills and optional built-in skill directories for SKILL.md folders."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()

    for skill_name in DEFAULT_INVEST_SKILLS:
        seen.add(skill_name)
        out.append(
            {
                "id": skill_name,
                "label": _INVEST_SKILL_LABELS.get(skill_name, skill_name),
                "default": "1",
            }
        )

    for base in (invest_skills_dir, *(extra_dirs or ())):
        root = Path(base)
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            if not child.is_dir() or child.name in seen or child.name.startswith("."):
                continue
            if (child / "SKILL.md").is_file():
                seen.add(child.name)
                out.append(
                    {
                        "id": child.name,
                        "label": _INVEST_SKILL_LABELS.get(child.name, child.name),
                        "default": "0",
                    }
                )
    return out


def _build_known_or_generic_wiki_profile(
    wiki_dir: Path,
    *,
    sort_order: int,
    has_buffett: bool = False,
) -> dict[str, Any]:
    wid = wiki_dir.name
    resolved = str(wiki_dir.resolve())
    if wid == "yapex_ob":
        return {
            "id": "yapex_ob",
            "name": "投研与认知库 (yapex_ob)",
            "root_path": resolved,
            "entry_page": "index.md",
            "schema_page": "SCHEMA.md",
            "agents_page": "AGENTS.md",
            "log_page": "log.md",
            "pinned_pages": ["index.md", "追踪台账.md", "定时任务台账.md", "SCHEMA.md", "log.md"],
            "include_top": [],
            "linked_wiki_ids": ["warren_buffett_wiki"] if has_buffett else [],
            "sort_order": sort_order,
        }
    if wid == "warren_buffett_wiki":
        return {
            "id": "warren_buffett_wiki",
            "name": "巴菲特知识库 (Buffett Wiki)",
            "root_path": resolved,
            "entry_page": "index.md",
            "schema_page": "SCHEMA.md",
            "agents_page": "",
            "log_page": "wiki/log.md",
            "pinned_pages": ["index.md", "SCHEMA.md", "wiki/log.md", "README.md"],
            "include_top": ["index.md", "SCHEMA.md", "README.md", "log.md", "wiki", "raw", "docs"],
            "linked_wiki_ids": [],
            "sort_order": sort_order,
        }
    entry_page = "index.md" if (wiki_dir / "index.md").is_file() else ("README.md" if (wiki_dir / "README.md").is_file() else "")
    schema_page = "SCHEMA.md" if (wiki_dir / "SCHEMA.md").is_file() else ""
    agents_page = "AGENTS.md" if (wiki_dir / "AGENTS.md").is_file() else ""
    log_page = "log.md" if (wiki_dir / "log.md").is_file() else ("wiki/log.md" if (wiki_dir / "wiki" / "log.md").is_file() else "")
    pinned = [p for p in (entry_page, schema_page, log_page) if p]
    return {
        "id": wid,
        "name": wid,
        "root_path": resolved,
        "entry_page": entry_page or "index.md",
        "schema_page": schema_page,
        "agents_page": agents_page,
        "log_page": log_page,
        "pinned_pages": pinned,
        "include_top": [],
        "linked_wiki_ids": [],
        "sort_order": sort_order,
    }


def default_wiki_profiles() -> list[dict[str, Any]]:
    """Discover default local LLM Wiki profiles unless overridden by AI_DESK_WIKIS_JSON / WIKI_DESK_WIKIS_JSON."""
    env_raw = _env_opt("AI_DESK_WIKIS_JSON", "WIKI_DESK_WIKIS_JSON")
    if env_raw is not None:
        raw_str = env_raw.strip()
        if not raw_str:
            return []
        try:
            parsed = json.loads(raw_str)
            if isinstance(parsed, list):
                return [item for item in parsed if isinstance(item, dict)]
        except json.JSONDecodeError:
            return []

    wikis_root_raw = _env("AI_DESK_WIKIS_ROOT", "WIKI_DESK_WIKIS_ROOT").strip()
    if wikis_root_raw:
        root_dir = Path(wikis_root_raw).expanduser()
        if _env_bool("AI_DESK_AUTO_INIT_PLAYGROUND", default=False):
            from .wiki_engine import ensure_playground_wiki

            ensure_playground_wiki(root_dir)
        if root_dir.is_dir():
            children = [
                c
                for c in sorted(root_dir.iterdir(), key=lambda p: p.name.lower())
                if c.is_dir()
                and not c.name.startswith(".")
                and (
                    (c / "index.md").is_file()
                    or (c / "SCHEMA.md").is_file()
                    or (c / "README.md").is_file()
                    or (c / ".git").exists()
                )
            ]
            has_buffett = any(c.name == "warren_buffett_wiki" for c in children)
            # Keep yapex_ob first if present
            children.sort(key=lambda p: (0 if p.name == "yapex_ob" else (1 if p.name == "warren_buffett_wiki" else 2), p.name.lower()))
            return [
                _build_known_or_generic_wiki_profile(c, sort_order=idx, has_buffett=has_buffett)
                for idx, c in enumerate(children)
            ]
        return []

    profiles: list[dict[str, Any]] = []
    workspace = Path.home() / "workspace"

    yapex_dir = workspace / "yapex_ob"
    buffett_dir = workspace / "warren_buffett_wiki"
    if yapex_dir.is_dir():
        profiles.append(
            _build_known_or_generic_wiki_profile(yapex_dir, sort_order=0, has_buffett=buffett_dir.is_dir())
        )

    if buffett_dir.is_dir():
        profiles.append(
            _build_known_or_generic_wiki_profile(buffett_dir, sort_order=1, has_buffett=True)
        )

    return profiles


def _default_data_dir() -> Path:
    env_dir = _env("AI_DESK_DATA_DIR", "WIKI_DESK_DATA_DIR").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    state_root = Path.home() / ".local" / "state"
    ai_dir = state_root / "ai-desk"
    legacy_dir = state_root / "wiki-desk"
    if ai_dir.exists():
        return ai_dir.resolve()
    if legacy_dir.exists():
        return legacy_dir.resolve()
    return ai_dir.resolve()


def _default_t3_bin() -> str:
    env_bin = _env("AI_DESK_T3_BIN", "WIKI_DESK_T3_BIN").strip()
    if env_bin:
        return env_bin
    found = shutil.which("t3")
    if found:
        return found
    return str(Path.home() / ".local" / "bin" / "t3")


def _default_pi_bin() -> str:
    env_bin = _env("AI_DESK_PI_BIN").strip()
    if env_bin:
        return env_bin
    found = shutil.which("pi")
    if found:
        return found
    return str(Path.home() / ".local" / "bin" / "pi")


def _default_pi_auth_file() -> Path:
    env_path = _env("AI_DESK_PI_AUTH_FILE").strip()
    if env_path:
        return Path(env_path).expanduser()
    if "PYTEST_CURRENT_TEST" in os.environ:
        return Path("/nonexistent-pytest-pi-auth.json")
    return Path.home() / ".pi" / "agent" / "auth.json"


def _default_zg_bin() -> str:
    env_bin = _env("AI_DESK_ZG_BIN", "WIKI_DESK_ZG_BIN").strip()
    if env_bin:
        return env_bin
    found = shutil.which("zg")
    if found:
        return found
    return str(Path.home() / ".local" / "bin" / "zg")


def _default_frontend_dist() -> Path:
    repo_root = Path(__file__).resolve().parents[2]
    return repo_root / "frontend" / "dist"


def _default_gemini_dock_url() -> str:
    for key in ("AI_DESK_GEMINI_DOCK_URL", "WIKI_DESK_GEMINI_DOCK_URL", "GEMINIDOCK_DAEMON_URL"):
        val = os.environ.get(key, "").strip()
        if val:
            return val.rstrip("/")
    return DEFAULT_GEMINI_DOCK_URL


def _default_ir_materials_dir() -> Path:
    env_dir = _env("AI_DESK_IR_MATERIALS_DIR", "WIKI_DESK_IR_MATERIALS_DIR").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / "workspace" / "ir-materials"


def _default_invest_db_dir() -> Path:
    env_dir = (
        _env("AI_DESK_INVEST_DB_DIR", "WIKI_DESK_INVEST_DB_DIR").strip()
        or os.environ.get("INVEST_DB_ROOT", "").strip()
    )
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / "workspace" / "invest-db"


def _default_data_pipeline_dir() -> Path:
    env_dir = _env("AI_DESK_DATA_PIPELINE_DIR", "WIKI_DESK_DATA_PIPELINE_DIR").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    candidates = (
        Path.home() / "workspace" / "invest-skills" / "skills" / "data-pipeline",
        Path("/Users/Shared/workspace/invest-skills/skills/data-pipeline"),
        Path.home() / ".gemini" / "config" / "skills" / "data-pipeline",
        Path.home() / "workspace" / "yapex-skills" / "data-pipeline",
    )
    for c in candidates:
        if (c / "scripts" / "data_pipeline.py").is_file():
            return c
    return candidates[0]


def _default_invest_skills_dir() -> Path:
    env_dir = _env("AI_DESK_INVEST_SKILLS_DIR").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / "workspace" / "invest-skills" / "skills"


def _default_builtin_skills_dir() -> Path:
    env_dir = _env("AI_DESK_BUILTIN_SKILLS_DIR").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path(__file__).resolve().parents[2] / "skills"


def _default_portfolio_tracking_path() -> Path:
    env_path = _env("AI_DESK_PORTFOLIO_TRACKING_PATH").strip()
    if env_path:
        return Path(env_path).expanduser()
    return Path.home() / ".gemini" / "config" / "skills" / "portfolio-tracker" / "config" / "tracking.json"


def _default_vic_dig_dir() -> Path:
    env_dir = _env("AI_DESK_VIC_DIG_DIR").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path("/Users/Shared/workspace/vic-dig")


def _default_sec_tickers_cache_path() -> Path:
    env_path = _env("AI_DESK_SEC_TICKERS_PATH").strip()
    if env_path:
        return Path(env_path).expanduser()
    return Path.home() / ".cache" / "invest_data" / "sec_company_tickers.json"


def _default_uv_bin() -> str:
    explicit = _env("AI_DESK_UV_BIN", "WIKI_DESK_UV_BIN").strip()
    if explicit:
        return explicit
    hb = Path("/opt/homebrew/bin/uv")
    if hb.is_file():
        return str(hb)
    return shutil.which("uv") or "uv"


def _default_ob_wiki_scripts_dir() -> Path:
    env_dir = _env("AI_DESK_OB_WIKI_SCRIPTS_DIR", "WIKI_DESK_OB_WIKI_SCRIPTS_DIR").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / "workspace" / "yapex-skills" / "ob-wiki" / "scripts"


def _default_gemini_dock_archive_dir() -> Path:
    env_dir = _env("AI_DESK_GEMINI_DOCK_ARCHIVE_DIR", "WIKI_DESK_GEMINI_DOCK_ARCHIVE_DIR").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / "workspace" / "gemini-dock" / "sandbox" / "archive"


def _default_prod_vault_path() -> Path:
    env_path = _env("AI_DESK_PROD_VAULT_PATH", "WIKI_DESK_PROD_VAULT_PATH").strip()
    if env_path:
        return Path(env_path).expanduser()
    return Path(DEFAULT_PROD_VAULT_PATH)


def _default_magpie_base_url() -> str:
    explicit = _env("AI_DESK_MAGPIE_URL", "WIKI_DESK_MAGPIE_URL").strip()
    return (explicit or DEFAULT_MAGPIE_BASE_URL).rstrip("/")


def _default_ollama_base_url() -> str:
    explicit = _env("AI_DESK_OLLAMA_URL", "WIKI_DESK_OLLAMA_URL").strip()
    return (explicit or DEFAULT_OLLAMA_BASE_URL).rstrip("/")


def _default_t3_attachments_dir() -> Path | None:
    env_dir = _env("AI_DESK_T3_ATTACHMENTS_DIR", "WIKI_DESK_T3_ATTACHMENTS_DIR").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    if "PYTEST_CURRENT_TEST" in os.environ:
        return None
    t3_home = os.environ.get("T3CODE_HOME", "").strip()
    if t3_home:
        return Path(t3_home).expanduser() / "userdata" / "attachments"
    return Path.home() / ".t3" / "userdata" / "attachments"


@dataclass
class Settings:
    data_dir: Path = field(default_factory=_default_data_dir)
    host: str = field(default_factory=lambda: _env("AI_DESK_HOST", "WIKI_DESK_HOST", DEFAULT_HOST))
    port: int = field(default_factory=lambda: int(_env("AI_DESK_PORT", "WIKI_DESK_PORT", str(DEFAULT_PORT))))
    extra_listen: list[str] = field(
        default_factory=lambda: [
            item.strip()
            for item in _env("AI_DESK_EXTRA_LISTEN", "WIKI_DESK_EXTRA_LISTEN", "").split(",")
            if item.strip()
        ]
    )
    ai_mode: str = field(default_factory=lambda: _env("AI_DESK_AI_MODE", "WIKI_DESK_AI_MODE", DEFAULT_AI_MODE))
    gemini_api_key: str = field(
        default_factory=lambda: os.environ.get("GEMINI_API_KEY")
        or os.environ.get("GOOGLE_API_KEY")
        or ""
    )
    gemini_model: str = field(
        default_factory=lambda: _env("AI_DESK_GEMINI_MODEL", "WIKI_DESK_GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
    )
    gemini_base_url: str = field(
        default_factory=lambda: _env("AI_DESK_GEMINI_BASE_URL", "WIKI_DESK_GEMINI_BASE_URL", DEFAULT_GEMINI_BASE_URL)
    )
    t3_bin: str = field(default_factory=_default_t3_bin)
    t3_project: str = field(default="")
    t3_attachments_dir: Path | None = field(default_factory=_default_t3_attachments_dir)
    t3_provider: str = field(
        default_factory=lambda: _env("AI_DESK_T3_PROVIDER", "WIKI_DESK_T3_PROVIDER", DEFAULT_T3_PROVIDER)
    )
    t3_model: str = field(
        default_factory=lambda: _env("AI_DESK_T3_MODEL", "WIKI_DESK_T3_MODEL", DEFAULT_T3_MODEL)
    )
    t3_model_catalog: list[dict[str, Any]] = field(default_factory=load_t3_model_catalog)
    t3_timeout_sec: float = 240.0
    pi_bin: str = field(default_factory=_default_pi_bin)
    pi_invest_agent_dir: Path | None = field(default=None)
    pi_auth_file: Path = field(default_factory=_default_pi_auth_file)
    pi_provider: str = field(default_factory=lambda: _env("AI_DESK_PI_PROVIDER", default=DEFAULT_PI_PROVIDER))
    pi_model: str = field(default_factory=lambda: _env("AI_DESK_PI_MODEL", default=DEFAULT_PI_MODEL))
    pi_thinking: str = field(default_factory=lambda: _env("AI_DESK_PI_THINKING", default=DEFAULT_PI_THINKING))
    pi_api_key: str = field(default_factory=lambda: _env("AI_DESK_PI_API_KEY", default=""))
    pi_base_url: str = field(default_factory=lambda: _env("AI_DESK_PI_BASE_URL", default=""))
    pi_api_style: str = field(default_factory=lambda: _env("AI_DESK_PI_API_STYLE", default=DEFAULT_PI_API_STYLE))
    pi_fallback_provider: str = field(
        default_factory=lambda: _env("AI_DESK_PI_FALLBACK_PROVIDER", default=DEFAULT_PI_FALLBACK_PROVIDER)
    )
    pi_fallback_model: str = field(
        default_factory=lambda: _env("AI_DESK_PI_FALLBACK_MODEL", default=DEFAULT_PI_FALLBACK_MODEL)
    )
    pi_heartbeat_timeout_sec: float = field(
        default_factory=lambda: float(_env("AI_DESK_PI_HEARTBEAT_TIMEOUT_SEC", default="180.0"))
    )
    zg_bin: str = field(default_factory=_default_zg_bin)
    gemini_dock_enabled: bool = field(
        default_factory=lambda: _env_bool("AI_DESK_ENABLE_GEMINIDOCK", "WIKI_DESK_ENABLE_GEMINIDOCK", default=True)
    )
    magpie_enabled: bool = field(
        default_factory=lambda: _env_bool("AI_DESK_ENABLE_MAGPIE", "WIKI_DESK_ENABLE_MAGPIE", default=True)
    )
    magpie_base_url: str = field(default_factory=_default_magpie_base_url)
    ollama_base_url: str = field(default_factory=_default_ollama_base_url)
    prod_vault_path: Path = field(default_factory=_default_prod_vault_path)
    gemini_dock_url: str = field(default_factory=_default_gemini_dock_url)
    gemini_dock_reserve_sec: float = field(
        default_factory=lambda: float(_env("AI_DESK_GEMINI_DOCK_RESERVE_SEC", "WIKI_DESK_GEMINI_DOCK_RESERVE_SEC", "0.0"))
    )
    gemini_dock_timeout_min: float = field(
        default_factory=lambda: float(_env("AI_DESK_GEMINI_DOCK_TIMEOUT_MIN", "WIKI_DESK_GEMINI_DOCK_TIMEOUT_MIN", "6.0"))
    )
    mineru_service_url: str = field(default_factory=_default_mineru_service_url)
    frontend_dist_dir: Path = field(default_factory=_default_frontend_dist)
    ir_materials_dir: Path = field(default_factory=_default_ir_materials_dir)
    invest_db_dir: Path = field(default_factory=_default_invest_db_dir)
    data_pipeline_dir: Path = field(default_factory=_default_data_pipeline_dir)
    invest_skills_dir: Path = field(default_factory=_default_invest_skills_dir)
    builtin_skills_dir: Path = field(default_factory=_default_builtin_skills_dir)
    portfolio_tracking_path: Path = field(default_factory=_default_portfolio_tracking_path)
    vic_dig_dir: Path = field(default_factory=_default_vic_dig_dir)
    sec_tickers_cache_path: Path = field(default_factory=_default_sec_tickers_cache_path)
    uv_bin: str = field(default_factory=_default_uv_bin)
    ob_wiki_scripts_dir: Path = field(default_factory=_default_ob_wiki_scripts_dir)
    gemini_dock_archive_dir: Path = field(default_factory=_default_gemini_dock_archive_dir)
    writeback_trigger_hooks: bool = field(
        default_factory=lambda: _env("AI_DESK_WRITEBACK_TRIGGER_HOOKS", "WIKI_DESK_WRITEBACK_TRIGGER_HOOKS", "1").strip() != "0"
    )
    auto_init_playground: bool = field(
        default_factory=lambda: _env_bool("AI_DESK_AUTO_INIT_PLAYGROUND", default=False)
    )
    legacy_ob_wiki_enabled: bool = field(
        default_factory=lambda: _env_bool("AI_DESK_LEGACY_OB_WIKI", default=True)
    )
    inbox_history_limit: int = field(
        default_factory=lambda: int(_env("AI_DESK_INBOX_HISTORY_LIMIT", "WIKI_DESK_INBOX_HISTORY_LIMIT", "20"))
    )
    inbox_retention_limit: int = field(
        default_factory=lambda: int(_env("AI_DESK_INBOX_RETENTION_LIMIT", "WIKI_DESK_INBOX_RETENTION_LIMIT", "50"))
    )
    inbox_max_content_bytes: int = field(
        default_factory=lambda: int(_env("AI_DESK_INBOX_MAX_BYTES", "WIKI_DESK_INBOX_MAX_BYTES", str(20 * 1024 * 1024)))
    )
    cors_origins: list[str] = field(
        default_factory=lambda: [
            item.strip()
            for item in _env("AI_DESK_CORS_ORIGINS", "WIKI_DESK_CORS_ORIGINS", "").split(",")
            if item.strip()
        ]
    )

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir).expanduser().resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.ir_materials_dir = Path(self.ir_materials_dir).expanduser().resolve()
        self.invest_db_dir = Path(self.invest_db_dir).expanduser().resolve()
        self.data_pipeline_dir = Path(self.data_pipeline_dir).expanduser().resolve()
        self.invest_skills_dir = Path(self.invest_skills_dir).expanduser().resolve()
        self.builtin_skills_dir = Path(self.builtin_skills_dir).expanduser().resolve()
        self.portfolio_tracking_path = Path(self.portfolio_tracking_path).expanduser()
        self.vic_dig_dir = Path(self.vic_dig_dir).expanduser()
        self.sec_tickers_cache_path = Path(self.sec_tickers_cache_path).expanduser()
        self.ob_wiki_scripts_dir = Path(self.ob_wiki_scripts_dir).expanduser().resolve()
        self.gemini_dock_archive_dir = Path(self.gemini_dock_archive_dir).expanduser().resolve()
        self.prod_vault_path = Path(self.prod_vault_path).expanduser().resolve()
        if not (self.t3_project or "").strip():
            env_t3_proj = (
                _env("AI_DESK_T3_PROJECT", "WIKI_DESK_T3_PROJECT")
                or _env("AI_DESK_PROJECT", "WIKI_DESK_PROJECT")
                or ""
            ).strip()
            room = (
                Path(env_t3_proj).expanduser().resolve()
                if env_t3_proj
                else (self.data_dir / "t3-desk-room").resolve()
            )
        else:
            room = Path(self.t3_project).expanduser().resolve()
        room.mkdir(parents=True, exist_ok=True)
        self.t3_project = str(room)
        if self.t3_attachments_dir is None:
            self.t3_attachments_dir = (self.data_dir / "_t3_attachments").resolve()
        else:
            self.t3_attachments_dir = Path(self.t3_attachments_dir).expanduser().resolve()
        if self.pi_invest_agent_dir is None:
            env_pi_dir = _env("AI_DESK_PI_INVEST_AGENT_DIR").strip()
            self.pi_invest_agent_dir = (
                Path(env_pi_dir).expanduser().resolve()
                if env_pi_dir
                else (self.data_dir / "pi-invest-agent").resolve()
            )
        else:
            self.pi_invest_agent_dir = Path(self.pi_invest_agent_dir).expanduser().resolve()
        self.pi_invest_agent_dir.mkdir(parents=True, exist_ok=True)
        self.pi_auth_file = Path(self.pi_auth_file).expanduser()
        self.inbox_docs_dir.mkdir(parents=True, exist_ok=True)
        self.qa_visuals_dir.mkdir(parents=True, exist_ok=True)
        self.research_runs_dir.mkdir(parents=True, exist_ok=True)

    @property
    def db_path(self) -> Path:
        ai_db = self.data_dir / "ai_desk.sqlite"
        legacy_db = self.data_dir / "wiki_desk.sqlite"
        if ai_db.exists():
            return ai_db
        if legacy_db.exists():
            return legacy_db
        return ai_db

    @property
    def inbox_docs_dir(self) -> Path:
        return self.data_dir / "inbox_docs"

    @property
    def qa_visuals_dir(self) -> Path:
        return self.data_dir / "qa_visuals"

    @property
    def research_runs_dir(self) -> Path:
        return self.data_dir / "research_runs"


def parse_host_path_map() -> list[tuple[str, str]]:
    """Parse AI_DESK_HOST_PATH_MAP='host=container;...' and AI_DESK_HOST_DATA_ROOT into (host, container) prefix pairs."""
    pairs: list[tuple[str, str]] = []
    raw_map = _env("AI_DESK_HOST_PATH_MAP", "WIKI_DESK_HOST_PATH_MAP").strip()
    if raw_map:
        for entry in raw_map.split(";"):
            if "=" not in entry:
                continue
            host_p, cont_p = entry.split("=", 1)
            h_clean = host_p.strip().replace("\\", "/").rstrip("/")
            c_clean = cont_p.strip().replace("\\", "/").rstrip("/")
            if h_clean and c_clean:
                pairs.append((h_clean, c_clean))
    host_data_root = (
        _env("AI_DESK_HOST_DATA_ROOT", "WIKI_DESK_HOST_DATA_ROOT").strip()
        or _env("AI_DESK_DATA_ROOT").strip()
    ).replace("\\", "/").rstrip("/")
    if host_data_root.startswith("/") and host_data_root != "/data" and not any(c == "/data" for _, c in pairs):
        pairs.append((host_data_root, "/data"))
    return pairs


def map_host_to_container_path(raw_path: str) -> str:
    """Rewrite configured host path prefixes into container paths (longest host prefix first)."""
    s = (raw_path or "").strip()
    if not s:
        return ""
    s_norm = s.replace("\\", "/")
    pairs = sorted(parse_host_path_map(), key=lambda item: len(item[0]), reverse=True)
    for host_p, cont_p in pairs:
        if s_norm == host_p:
            return cont_p
        if s_norm.startswith(host_p + "/"):
            return cont_p + s_norm[len(host_p) :]
    return s_norm


def map_container_to_host_path(raw_path: str) -> str:
    """Rewrite configured container path prefixes into host paths (longest container prefix first)."""
    s = (raw_path or "").strip()
    if not s:
        return ""
    s_norm = s.replace("\\", "/")
    pairs = sorted(parse_host_path_map(), key=lambda item: len(item[1]), reverse=True)
    for host_p, cont_p in pairs:
        if s_norm == cont_p:
            return host_p
        if s_norm.startswith(cont_p + "/"):
            return host_p + s_norm[len(cont_p) :]
    return s_norm


def resolve_geminidock_archive_dir(settings: Settings, raw_archive_dir: str) -> str:
    """Translate a host-returned GeminiDock archive_dir into a readable local/container path."""
    s = (raw_archive_dir or "").strip()
    if not s:
        return ""
    mapped = map_host_to_container_path(s)
    try:
        if Path(mapped).is_dir():
            return mapped
    except OSError:
        pass
    name = Path(mapped.rstrip("/\\")).name
    if name and name not in (".", "..") and "/" not in name and "\\" not in name:
        try:
            archive_root = settings.gemini_dock_archive_dir.resolve()
            cand = (archive_root / name).resolve()
            if cand.is_relative_to(archive_root) and cand.is_dir():
                return str(cand)
        except OSError:
            pass
    return mapped
