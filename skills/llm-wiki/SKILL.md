---
name: llm-wiki
description: Standard open-source LLM Wiki layout and CLI (`ai-desk wiki`). Use when initializing, writing, updating, archiving, or linting Markdown knowledge bases.
---

# LLM Wiki (`ai-desk wiki`)

Generic, zero-external-dependency Markdown knowledge base engine built into AI Desk.

## Standard Directory Layout

```text
<vault>/
├── index.md              # Sectioned navigation index
├── SCHEMA.md             # Knowledge base schema & frontmatter rules
├── log.md                # Append-only change log
├── entities/             # Company & organization live pages
├── concepts/             # Methodology & concept live pages
├── industries/           # Industry structure & cycle live pages
├── research/             # Topic research live pages
├── people/               # People & viewpoints live pages
├── topics/               # Cross-cutting topic live pages
├── raw/
│   ├── reports/{company}/ # Company reports (fixed names rotate priors to _archive/)
│   ├── ideas/{category}/  # Notes, Q&A syntheses, transcripts
│   └── mp/                # Clipped web articles
└── assets/               # Charts, images, and interactive HTML visuals
```

## CLI Usage

```bash
# Initialize a new wiki (creates skeleton + git repo)
ai-desk wiki init /path/to/vault --title "My Research Wiki"

# Create or update a live page (auto-updates index.md and log.md; optional OKF metadata flags)
ai-desk wiki page --vault /path/to/vault --type entity --name "Acme Corp" --file note.md
ai-desk wiki page --vault /path/to/vault --type entity --name "Acme Corp" --description "One-line summary" --stale-after 2027-03-31 --file note.md

# Surgically record human verification, description, or review deadline without re-serializing unrelated YAML keys
ai-desk wiki verify --vault /path/to/vault --path entities/Acme\ Corp.md --by process:invest-workup-l0 --stale-after 2027-06-30 --json

# Write a dated or fixed-name company report (prior fixed-name reports auto-archive)
ai-desk wiki report --vault /path/to/vault --company "Acme Corp" --title "2026Q3财报拆解" --file report.md
ai-desk wiki report --vault /path/to/vault --company "Acme Corp" --title "3R分析" --name "3R分析" --file 3r.md

# Save an idea / Q&A note or clipped article
ai-desk wiki idea --vault /path/to/vault --title "Pricing Power Notes" --category "对话产出" --file note.md
ai-desk wiki mp --vault /path/to/vault --title "Article Title" --file article.md

# Store an asset file (prints final absolute path)
ai-desk wiki asset --vault /path/to/vault --file chart.html --name revenue-bridge --company "Acme"

# Run built-in 13-item health lint
ai-desk wiki lint /path/to/vault --json
```
