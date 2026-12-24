export interface IngestPlanLike {
  items?: Array<{ id?: string }> | null
  to_write?: Array<{ target_rel_path?: string }> | null
}

export interface IngestRunLike {
  target_paths?: string[] | null
  lint_report?: { regressed?: boolean } | null
}

export function shouldAutoExecuteInboxIngest(plan: IngestPlanLike | null | undefined): boolean {
  if (!plan) return false
  const itemCount = plan.items?.length ?? 0
  const writeCount = plan.to_write?.length ?? 0
  return itemCount <= 1 && writeCount >= 1
}

export function resolveDefaultIngestWikiId(
  wikis: Array<{ id: string }>,
  activeWikiId: string
): string {
  return (
    wikis.find((w) => w.id === 'yapex_ob')?.id ||
    wikis.find((w) => w.id === activeWikiId)?.id ||
    wikis[0]?.id ||
    activeWikiId ||
    ''
  )
}

export function pickPrimaryIngestedPath(targetPaths: string[] | null | undefined): string {
  const list = targetPaths || []
  for (const raw of list) {
    const p = String(raw || '').trim()
    if (!p || !p.endsWith('.md')) continue
    if (p === 'index.md' || p === 'log.md' || p === 'wiki/log.md') continue
    if (p.includes('_archive/')) continue
    return p
  }
  return ''
}

export function formatIngestSuccessToast(run: IngestRunLike, fallbackTitle: string): string {
  const primary = pickPrimaryIngestedPath(run.target_paths)
  const label = primary || fallbackTitle
  if (run.lint_report?.regressed) {
    return `⚠️ 已入库（Lint 有变化）：${label}`
  }
  return `已入库：${label}`
}
