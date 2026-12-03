import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'
import { defineConfig, globalIgnores } from 'eslint/config'

export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      ecmaVersion: 2020,
      globals: globals.browser,
    },
  },
  {
    // One markdown renderer: a call site that imports react-markdown
    // itself drops the shared plugins and table handling (a workspace
    // assistant table once showed as raw pipes that way).
    // xlsx is about a quarter of the app's code: one static import puts
    // it in the bundle every page load pays for, so it is only ever
    // `await import('xlsx')`-ed (spreadsheet viewer, table download).
    // Tests are not bundled.
    files: ['**/*.{ts,tsx}'],
    ignores: ['src/components/markdown/AppMarkdown.tsx', 'src/__tests__/**', 'src/test/**'],
    rules: {
      '@typescript-eslint/no-restricted-imports': ['error', {
        paths: [
          {
            name: 'react-markdown',
            allowTypeImports: true,
            message: 'Render markdown with <AppMarkdown> (src/components/markdown/AppMarkdown.tsx).',
          },
          {
            name: 'xlsx',
            allowTypeImports: true,
            message: "Load it on demand: `await import('xlsx')` (it would weigh on every page load).",
          },
        ],
      }],
    },
  },
])
