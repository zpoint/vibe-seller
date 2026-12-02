// The message the add-model dialog shows for a failed save-probe,
// keyed by the probe's stable ``code`` (lib/aiSetup.ts's server
// counterpart: ``app/ai/profile_validation.py``). The keyed-native-
// Claude outcomes (no base URL in the form) get their own
// plain-language sentence shown ALONE — the sentence already says what
// happened and what to do, and the raw server error names env vars a
// seller has never seen. Everything else keeps the existing
// "connection test failed" prefix with the provider's own message.

/** The sentence key for a code, when it has one. */
const CODE_SENTENCE_KEYS: Record<string, string> = {
  not_claude_key: 'profiles.validationNotClaudeKey',
}

/** The keyed-native-Claude codes: no base URL in the form, so ``auth``
 *  and ``unreachable`` mean the Claude key was rejected / Claude could
 *  not be reached — the plain-sentence cases. */
function plainSentenceKey(
  code: string | undefined,
  hasBaseUrl: boolean,
): string {
  if (code !== undefined && CODE_SENTENCE_KEYS[code]) {
    return CODE_SENTENCE_KEYS[code]
  }
  if (!hasBaseUrl && code === 'auth') {
    return 'profiles.validationClaudeKeyRejected'
  }
  if (!hasBaseUrl && code === 'unreachable') {
    return 'profiles.validationClaudeUnreachable'
  }
  return ''
}

/** The complete error-box message for a failed save-probe, in the UI's
 *  language: the plain sentence ALONE for the keyed-native-Claude
 *  outcomes, the "connection test failed" prefix + provider message
 *  for every other failure. */
export function validationFailureMessage(
  t: (key: string) => string,
  i18n: { exists: (key: string) => boolean },
  code: string | undefined,
  hasBaseUrl: boolean,
  fallback: string | undefined,
): string {
  const key = plainSentenceKey(code, hasBaseUrl)
  if (key && i18n.exists(key)) return t(key)
  return `${t('profiles.validationFailed')}: ${fallback || ''}`.trim()
}
