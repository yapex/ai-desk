import { ChevronLeft } from 'lucide-react'
import type { EdgeSwipeVisualState } from '../utils/edgeSwipeBackCore'

interface EdgeSwipeBackIndicatorProps {
  gesture: EdgeSwipeVisualState
}

export function EdgeSwipeBackIndicator({ gesture }: EdgeSwipeBackIndicatorProps) {
  if (!gesture.active) return null

  const tx = Math.min(gesture.dx * 0.42, 46) - 10
  const opacity = Math.min(1, 0.35 + gesture.progress * 0.65)
  const railOpacity = Math.min(0.45, gesture.progress * 0.45)

  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed top-0 bottom-0 z-[60]"
      style={{ left: `${Math.max(0, gesture.originX)}px` }}
    >
      <div
        className="absolute inset-y-0 left-0 w-1.5"
        style={{
          background: `linear-gradient(to right, color-mix(in srgb, var(--wd-accent) ${Math.round(
            railOpacity * 100
          )}%, transparent), transparent)`,
        }}
      />
      <div
        className="absolute top-1/2 left-0 flex items-center gap-1 whitespace-nowrap rounded-r-full border border-l-0 px-3 py-2 text-xs font-semibold shadow-xl backdrop-blur-md transition-[background-color,color,transform] duration-100"
        style={{
          opacity,
          transform: `translate3d(${tx}px, -50%, 0) scale(${gesture.ready ? 1.04 : 1})`,
          ...(gesture.ready
            ? {
                backgroundColor: 'var(--wd-accent)',
                borderColor: 'var(--wd-accent)',
                color: '#ffffff',
              }
            : {
                backgroundColor: 'color-mix(in srgb, var(--wd-surface) 90%, transparent)',
                borderColor: 'var(--wd-border)',
                color: 'var(--wd-ink)',
              }),
        }}
      >
        <ChevronLeft className="h-4 w-4 shrink-0" />
        <span>{gesture.label}</span>
      </div>
    </div>
  )
}
