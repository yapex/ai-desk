import { useCallback, useEffect, useRef, useState } from 'react'
import {
  attachEdgeSwipeToDocument,
  IDLE_EDGE_SWIPE_VISUAL,
  type EdgeSwipeTarget,
  type EdgeSwipeVisualState,
} from './edgeSwipeBackCore'

export interface UseEdgeSwipeBackOptions {
  getTarget: () => EdgeSwipeTarget | null
  getMainOriginX: () => number
}

export function useEdgeSwipeBack({ getTarget, getMainOriginX }: UseEdgeSwipeBackOptions) {
  const [gesture, setGesture] = useState<EdgeSwipeVisualState>(IDLE_EDGE_SWIPE_VISUAL)
  const targetRef = useRef(getTarget)
  const originRef = useRef(getMainOriginX)

  targetRef.current = getTarget
  originRef.current = getMainOriginX

  useEffect(() => {
    return attachEdgeSwipeToDocument(document, {
      getTarget: () => targetRef.current(),
      getOriginX: () => originRef.current(),
      getIndicatorOriginX: () => originRef.current(),
      modalCheckDoc: document,
      onVisualChange: setGesture,
    })
  }, [])

  const registerIframeDocument = useCallback((iframeDoc: Document) => {
    return attachEdgeSwipeToDocument(iframeDoc, {
      getTarget: () => targetRef.current(),
      getOriginX: () => 0,
      getIndicatorOriginX: () => originRef.current(),
      modalCheckDoc: document,
      onVisualChange: setGesture,
    })
  }, [])

  return { gesture, registerIframeDocument }
}
