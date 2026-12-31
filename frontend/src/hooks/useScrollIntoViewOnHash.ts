import { useEffect } from 'react'

/** Fired (detail: an element id) right after the app navigates to a
 *  page section — the router changes the URL without a hashchange. */
const SCROLL_TO_EVENT = 'vibe:scroll-to'

/** Ask the page to bring element *id* into view (see the hook below). */
export function scrollToSection(id: string): void {
  window.dispatchEvent(new CustomEvent(SCROLL_TO_EVENT, { detail: id }))
}

/** How long the sections above may still load and push the target away. */
const SETTLE_MS = 3000

/**
 * Bring the element with *id* into view when a link points at it: on
 * mount when the URL's hash names it (the page was opened at it — the
 * element may only render once its data loaded), and whenever
 * ``scrollToSection(id)`` is called while it is already on screen.
 *
 * It stays there while the page settles: sections above that load later
 * would push it out of view again. The user's own scroll ends that.
 * *block* ``start`` suits a section that can be taller than the window.
 */
export function useScrollIntoViewOnHash(id: string, block: ScrollLogicalPosition = 'center'): void {
  useEffect(() => {
    let stop = () => {}
    const show = () => {
      stop()
      const target = document.getElementById(id)
      if (!target) return
      const bring = () => target.scrollIntoView({ block })
      bring()
      if (typeof ResizeObserver === 'undefined' || !target.parentElement) return
      const watch = new ResizeObserver(bring)
      watch.observe(target.parentElement)
      const timer = setTimeout(() => stop(), SETTLE_MS)
      const userMoves = ['wheel', 'touchmove', 'keydown', 'mousedown'] as const
      const onMove = () => stop()
      userMoves.forEach(e => window.addEventListener(e, onMove, { passive: true }))
      stop = () => {
        watch.disconnect()
        clearTimeout(timer)
        userMoves.forEach(e => window.removeEventListener(e, onMove))
        stop = () => {}
      }
    }
    if (window.location.hash === `#${id}`) show()
    const onEvent = (e: Event) => {
      if ((e as CustomEvent<string>).detail === id) show()
    }
    window.addEventListener(SCROLL_TO_EVENT, onEvent)
    return () => {
      stop()
      window.removeEventListener(SCROLL_TO_EVENT, onEvent)
    }
  }, [id, block])
}
