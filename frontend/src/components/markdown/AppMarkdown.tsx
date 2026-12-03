import Markdown, { type Components } from 'react-markdown'
import { REHYPE_PLUGINS, REMARK_PLUGINS } from '../../lib/markdownPlugins'
import { MarkdownTable } from './MarkdownTable'

const BASE_COMPONENTS: Components = { table: MarkdownTable }

/**
 * The app's only markdown renderer: GFM, long table cells wrapping, and
 * every table in its own scroll box with full-screen / copy / download
 * (MarkdownTable). A call site adds its own *components* (an in-app
 * Settings link) on top; it cannot drop the shared config — ESLint
 * refuses a `react-markdown` import anywhere but here.
 */
export function AppMarkdown({ children, components }: { children: string; components?: Components }) {
  return (
    <Markdown
      remarkPlugins={REMARK_PLUGINS}
      rehypePlugins={REHYPE_PLUGINS}
      components={components ? { ...BASE_COMPONENTS, ...components } : BASE_COMPONENTS}
    >
      {children}
    </Markdown>
  )
}
