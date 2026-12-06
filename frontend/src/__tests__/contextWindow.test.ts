/**
 * The chip badge shows the window Claude Code actually uses, not the
 * model's documented one: the same model with and without `[1m]` must
 * not both read "1M".
 */
import { describe, it, expect } from 'vitest'
import {
  claudeCodeWindow,
  effectiveWindowLabel,
  formatWindow,
  mainModel,
  modelWindow,
  parseWindow,
  windowMissing,
} from '../components/contextWindow'

describe('effectiveWindowLabel', () => {
  it('tells a [1m] id from its bare twin (MiniMax, no override)', () => {
    expect(effectiveWindowLabel('MiniMax-M3.1-Flash[1m]', '1M')).toBe('1M')
    expect(effectiveWindowLabel('MiniMax-M3.1-Flash', '1M')).toBe('200K')
  })

  it('CLAUDE_CODE_MAX_CONTEXT_TOKENS wins over the suffix', () => {
    expect(effectiveWindowLabel('qwen3.8-flash', '1M', '1000000')).toBe('1M')
    expect(effectiveWindowLabel('auto', undefined, '983616')).toBe('984K')
  })

  it('never exceeds the model itself', () => {
    expect(effectiveWindowLabel('k3.1-pro', '256K', '1048576')).toBe('256K')
    expect(effectiveWindowLabel('glm-4.7', '200K')).toBe('200K')
  })

  it('parses and formats window sizes', () => {
    expect(parseWindow('256K')).toBe(256_000)
    expect(parseWindow('1M')).toBe(1_000_000)
    expect(parseWindow(undefined)).toBeUndefined()
    expect(formatWindow(1_048_576)).toBe('1M')
    expect(formatWindow(200_000)).toBe('200K')
    expect(claudeCodeWindow('x', 'not-a-number')).toBe(200_000)
  })
})

describe('the window a non-Claude profile must carry', () => {
  it('is required for a non-Claude model, never for Claude', () => {
    expect(windowMissing({ ANTHROPIC_MODEL: 'relay-x' })).toBe(true)
    expect(windowMissing({ ANTHROPIC_MODEL: 'claude-sonnet-5-5' })).toBe(false)
    expect(windowMissing({ ANTHROPIC_MODEL: 'us.anthropic.claude-x' })).toBe(false)
    expect(windowMissing({})).toBe(false)
  })

  it('reads an alias through its tier var', () => {
    const env = { ANTHROPIC_MODEL: 'sonnet', ANTHROPIC_DEFAULT_SONNET_MODEL: 'relay-x' }
    expect(mainModel(env)).toBe('relay-x')
    expect(windowMissing(env)).toBe(true)
    expect(windowMissing({ ANTHROPIC_MODEL: 'opus' })).toBe(false)
  })

  it('takes Claude Code\'s floor: below 100K or not a number is missing', () => {
    expect(windowMissing({ ANTHROPIC_MODEL: 'relay-x', CLAUDE_CODE_AUTO_COMPACT_WINDOW: '99999' })).toBe(true)
    expect(windowMissing({ ANTHROPIC_MODEL: 'relay-x', CLAUDE_CODE_AUTO_COMPACT_WINDOW: '1M' })).toBe(true)
    expect(windowMissing({ ANTHROPIC_MODEL: 'relay-x', CLAUDE_CODE_AUTO_COMPACT_WINDOW: '100000' })).toBe(false)
  })

  it('a model\'s window: the catalog\'s, else 1M for [1m], else unknown', () => {
    const catalogs = [[{ id: 'Qwen3.8-Max', window: 983616 }], undefined]
    expect(modelWindow('qwen3.8-max', catalogs)).toBe(983616)
    expect(modelWindow('relay-x[1m]', catalogs)).toBe(1_000_000)
    expect(modelWindow('relay-x', catalogs)).toBeUndefined()
  })
})
