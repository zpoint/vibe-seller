import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { Tooltip } from '../components/ui/Tooltip'

function renderTooltip() {
  return render(
    <Tooltip label="Contact us">
      <button type="button" aria-label="Contact us">Mail</button>
    </Tooltip>,
  )
}

describe('Tooltip', () => {
  it('shows styled text on hover without duplicating the button name', async () => {
    const user = userEvent.setup()
    renderTooltip()
    const button = screen.getByRole('button', { name: 'Contact us' })
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()

    await user.hover(button)
    const tooltip = screen.getByRole('tooltip')
    expect(tooltip).toHaveTextContent('Contact us')
    expect(tooltip).toHaveClass(
      'bg-gray-900', 'text-white', 'opacity-100', 'motion-reduce:transition-none',
    )
    expect(button).toHaveAttribute('aria-describedby', tooltip.id)
    expect(screen.getAllByRole('button', { name: 'Contact us' })).toHaveLength(1)

    await user.unhover(button)
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
    expect(button).not.toHaveAttribute('aria-describedby')
  })

  it('shows the same description on keyboard focus and hides it on blur', async () => {
    const user = userEvent.setup()
    renderTooltip()
    const button = screen.getByRole('button', { name: 'Contact us' })

    await user.tab()
    expect(button).toHaveFocus()
    expect(screen.getByRole('tooltip')).toHaveTextContent('Contact us')

    await user.tab()
    expect(button).not.toHaveFocus()
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
  })
})
