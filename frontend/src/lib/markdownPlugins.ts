import remarkGfm from 'remark-gfm'

/**
 * The remark / rehype config shared by EVERY markdown renderer in the
 * app — the task conversation, plan cards, questions, workspace viewers
 * and the workspace assistant. Only `components/markdown/AppMarkdown`
 * imports it; every call site renders through that component (an ESLint
 * rule refuses `react-markdown` anywhere else), so no call site can
 * drop a plugin.
 *
 * GFM (tables, strikethrough, autolinks, task lists) is part of what
 * the agents actually emit: an assistant answer with a `| a | b |`
 * table renders as raw text without it (the workspace assistant's bug).
 */
export const REMARK_PLUGINS = [remarkGfm]

/** A table cell wider than this (in half-width characters) wraps. */
export const LONG_CELL_WIDTH = 40

/** The class a long cell gets; index.css lets it wrap. */
export const WRAP_CELL_CLASS = 'md-cell-wrap'

// Han, kana, hangul, CJK punctuation and full-width forms: two columns.
const WIDE_CHAR = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\u3000-\u303f\uff00-\uffef]/u

/** Display width of *text*: a CJK / full-width character counts as two. */
export function textWidth(text: string): number {
  let width = 0
  for (const ch of text) width += WIDE_CHAR.test(ch) ? 2 : 1
  return width
}

interface HastNode {
  type: string
  tagName?: string
  value?: string
  properties?: { className?: unknown }
  children?: HastNode[]
}

function textOf(node: HastNode): string {
  if (node.type === 'text') return node.value ?? ''
  return (node.children ?? []).map(textOf).join('')
}

function markLongCells(node: HastNode): void {
  if (node.type === 'element' && (node.tagName === 'td' || node.tagName === 'th')) {
    if (textWidth(textOf(node).trim()) > LONG_CELL_WIDTH) {
      const props = (node.properties ??= {})
      const cls = Array.isArray(props.className) ? props.className : []
      props.className = [...cls, WRAP_CELL_CLASS]
    }
    return
  }
  for (const child of node.children ?? []) markLongCells(child)
}

/**
 * Tables keep short cells — numbers, names, SKUs — on one line, but a
 * long cell (a reason, a note) must wrap, or one sentence stretches the
 * table far past the page. CSS cannot see a cell's length, so this
 * marks the long ones once, when the markdown is parsed.
 */
function rehypeWrapLongCells() {
  return (tree: HastNode) => markLongCells(tree)
}

export const REHYPE_PLUGINS = [rehypeWrapLongCells]
