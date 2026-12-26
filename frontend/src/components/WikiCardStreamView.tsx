import { useCallback, useEffect, useState } from 'react'
import { Loader2, RefreshCw, Search } from 'lucide-react'
import { api } from '../api/client'
import type { KnowledgeCardItemData, WikiCardsResponse } from '../types'
import { KnowledgeCardItem } from './KnowledgeCardItem'

interface WikiCardStreamViewProps {
  wikiId: string
  onOpenPage: (wikiId: string, relPath: string) => void
  onContinueChat: (card: KnowledgeCardItemData) => void
  onNotify?: (msg: string) => void
  onSwitchToDirectory: () => void
}

export function WikiCardStreamView({
  wikiId,
  onOpenPage,
  onContinueChat,
  onNotify,
  onSwitchToDirectory,
}: WikiCardStreamViewProps) {
  const [data, setData] = useState<WikiCardsResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [cluster, setCluster] = useState<string>('all')
  const [kind, setKind] = useState<string>('all')
  const [verdict, setVerdict] = useState<string>('active')
  const [sort, setSort] = useState<'outlet' | 'recent' | 'dormant'>('outlet')
  const [q, setQ] = useState('')
  const [includeLinked, setIncludeLinked] = useState(true)

  const loadCards = useCallback(async () => {
    if (!wikiId) return
    setLoading(true)
    try {
      const res = await api.getWikiCards(wikiId, {
        include_linked: includeLinked,
        cluster: cluster === 'all' ? '' : cluster,
        kind,
        verdict,
        sort,
        q,
        limit: 180,
      })
      setData(res)
    } finally {
      setLoading(false)
    }
  }, [wikiId, includeLinked, cluster, kind, verdict, sort, q])

  useEffect(() => {
    const t = window.setTimeout(() => void loadCards(), 120)
    return () => window.clearTimeout(t)
  }, [loadCards])

  const handleStateChanged = (wid: string, rp: string, patch: Partial<KnowledgeCardItemData>) => {
    setData((prev) => {
      if (!prev) return prev
      return {
        ...prev,
        cards: prev.cards.map((c) =>
          c.wiki_id === wid && c.rel_path === rp ? { ...c, ...patch } : c
        ),
      }
    })
  }

  const handleArchived = (wid: string, rp: string) => {
    setData((prev) => {
      if (!prev) return prev
      return {
        ...prev,
        unclassified_spark_count: Math.max(0, prev.unclassified_spark_count - 1),
        cards: prev.cards.filter((c) => !(c.wiki_id === wid && c.rel_path === rp)),
      }
    })
  }

  return (
    <div
      className="flex h-full min-h-0 flex-1 flex-col overflow-hidden"
      style={{ backgroundColor: 'var(--wd-bg)', color: 'var(--wd-ink)' }}
    >
      {/* Top Toolbar */}
      <div
        className="border-b px-4 py-3 space-y-2.5 shrink-0"
        style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-bold">主题卡片网</h2>
            {data && (
              <span className="text-[11px] opacity-60">
                共 {data.total_cards} 张（活跃 {data.total_active} · 未分类存量 {data.unclassified_spark_count}）
              </span>
            )}
          </div>
          <div className="flex items-center gap-1.5">
            <label className="inline-flex items-center gap-1 text-[11px] opacity-75 cursor-pointer">
              <input
                type="checkbox"
                checked={includeLinked}
                onChange={(e) => setIncludeLinked(e.target.checked)}
                className="accent-[var(--wd-accent)]"
              />
              含参考库（巴菲特）
            </label>
            <button
              type="button"
              onClick={() => void loadCards()}
              className="rounded-lg border p-1.5 hover:bg-black/5"
              style={{ borderColor: 'var(--wd-border)' }}
              title="刷新卡片网"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            </button>
            <button
              type="button"
              onClick={onSwitchToDirectory}
              className="rounded-lg border px-2.5 py-1 text-xs font-medium hover:bg-black/5"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              📖 切回目录精读
            </button>
          </div>
        </div>

        {/* Cluster Capsules */}
        <div className="flex flex-wrap gap-1.5">
          <button
            type="button"
            onClick={() => setCluster('all')}
            className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
              cluster === 'all' ? 'text-white' : 'opacity-75 hover:opacity-100'
            }`}
            style={
              cluster === 'all'
                ? { backgroundColor: 'var(--wd-accent)', borderColor: 'var(--wd-accent)' }
                : { borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }
            }
          >
            全部主题
          </button>
          {(data?.clusters || []).map((cl) => (
            <button
              key={cl.name}
              type="button"
              onClick={() => setCluster(cluster === cl.name ? 'all' : cl.name)}
              className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                cluster === cl.name ? 'text-white' : 'opacity-80 hover:opacity-100'
              }`}
              style={
                cluster === cl.name
                  ? { backgroundColor: 'var(--wd-accent)', borderColor: 'var(--wd-accent)' }
                  : { borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }
              }
            >
              {cl.name} <span className="opacity-70">{cl.count}</span>
            </button>
          ))}
        </div>

        {/* Filters & Search */}
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div
            className="flex flex-1 min-w-[180px] items-center gap-1.5 rounded-lg border px-2.5 py-1"
            style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
          >
            <Search className="h-3.5 w-3.5 opacity-50" />
            <input
              type="text"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="搜标题、摘要、标的或主题…"
              className="flex-1 bg-transparent outline-none"
            />
          </div>
          <select
            value={kind}
            onChange={(e) => setKind(e.target.value)}
            className="rounded-lg border px-2 py-1"
            style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
          >
            <option value="all">全部类型</option>
            <option value="concept">概念活页</option>
            <option value="entity_verdict">公司判定</option>
            <option value="research">专题研究</option>
            <option value="topic_people">主题/人物</option>
            <option value="unmined_spark">待挖掘碎片</option>
            <option value="unclassified">未分类存量</option>
          </select>
          <select
            value={verdict}
            onChange={(e) => setVerdict(e.target.value)}
            className="rounded-lg border px-2 py-1"
            style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
          >
            <option value="active">未屏蔽</option>
            <option value="useful">标为有用</option>
            <option value="dismissed">已不要/归档</option>
            <option value="all">全部状态</option>
          </select>
          <select
            value={sort}
            onChange={(e) => setSort(e.target.value as 'outlet' | 'recent' | 'dormant')}
            className="rounded-lg border px-2 py-1"
            style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
          >
            <option value="outlet">按出口密度</option>
            <option value="recent">按最近更新</option>
            <option value="dormant">按最沉睡（待唤醒）</option>
          </select>
        </div>
      </div>

      {/* Cards Grid */}
      <div className="flex-1 overflow-y-auto p-4">
        <div className="mx-auto max-w-4xl space-y-3">
          {loading && !data ? (
            <div className="flex items-center justify-center gap-2 py-16 text-xs opacity-60">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在构建全库卡片投影…
            </div>
          ) : !data || data.cards.length === 0 ? (
            <div
              className="rounded-2xl border border-dashed p-12 text-center text-xs opacity-60"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              当前筛选下暂无匹配卡片
            </div>
          ) : (
            data.cards.map((card) => (
              <KnowledgeCardItem
                key={`${card.wiki_id}:${card.rel_path}`}
                card={card}
                onSelectCluster={(cl) => setCluster(cl)}
                onOpenPage={onOpenPage}
                onContinueChat={onContinueChat}
                onStateChanged={handleStateChanged}
                onArchived={handleArchived}
                onNotify={onNotify}
              />
            ))
          )}
        </div>
      </div>
    </div>
  )
}
