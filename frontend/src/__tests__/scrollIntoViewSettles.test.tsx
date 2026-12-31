/** A linked settings section stays in view while the ones above load. */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { render } from '@testing-library/react'
import { scrollToSection, useScrollIntoViewOnHash } from '../hooks/useScrollIntoViewOnHash'

function Section() {
  useScrollIntoViewOnHash('target', 'start')
  return <div><div id="target" /></div>
}

describe('useScrollIntoViewOnHash', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('follows a late layout change until the user scrolls', () => {
    let resized = () => {}
    const disconnect = vi.fn()
    vi.stubGlobal('ResizeObserver', class {
      constructor(cb: () => void) { resized = cb }
      observe() {}
      disconnect = disconnect
    })
    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll
    render(<Section />)
    expect(scroll).not.toHaveBeenCalled()
    scrollToSection('target')
    resized()
    expect(scroll).toHaveBeenCalledTimes(2)
    expect(scroll).toHaveBeenLastCalledWith({ block: 'start' })
    window.dispatchEvent(new Event('wheel'))
    expect(disconnect).toHaveBeenCalled()
  })
})
