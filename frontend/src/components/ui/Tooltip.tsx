import { cloneElement, useId, useState, type ReactElement } from 'react'

type TooltipChildProps = {
  'aria-describedby'?: string
}

/** A compact styled description shown while its trigger is hovered or focused. */
export function Tooltip({ label, children }: {
  label: string
  children: ReactElement<TooltipChildProps>
}) {
  const tooltipId = useId()
  const [hovered, setHovered] = useState(false)
  const [focused, setFocused] = useState(false)
  const open = hovered || focused
  const describedBy = [
    children.props['aria-describedby'],
    open ? tooltipId : undefined,
  ].filter(Boolean).join(' ') || undefined

  return (
    <span
      className="relative inline-flex shrink-0"
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      onFocus={() => setFocused(true)}
      onBlur={() => setFocused(false)}
    >
      {cloneElement(children, { 'aria-describedby': describedBy })}
      <span
        id={tooltipId}
        role="tooltip"
        aria-hidden={!open}
        className={`pointer-events-none absolute left-1/2 top-full z-50 mt-2 -translate-x-1/2 whitespace-nowrap rounded-md bg-gray-900 px-2 py-1 text-xs font-medium text-white shadow-lg transition-opacity duration-150 motion-reduce:transition-none ${open ? 'visible opacity-100' : 'invisible opacity-0'}`}
      >
        {label}
      </span>
    </span>
  )
}
