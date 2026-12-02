// The sentence the add-model dialog shows for a failed save-probe,
// keyed by the probe's stable ``code`` (lib/aiSetup.ts's server
// counterpart: ``app/ai/profile_validation.py``). The keyed-native-
// Claude outcomes (no base URL in the form) get their own
// plain-language sentence — the raw server error names env vars a
// seller has never seen. Everything else keeps the provider's own
// message as the fallback, as before.

/** The code the server's save-probe can answer, mapped to the
 *  translation key carrying its sentence. */
const CODE_SENTENCE_KEYS: Record<string, string> = {
  not_claude_key: 'profiles.validationNotClaudeKey',
}

/** The sentence for a failed save-probe, in the UI's language.
 *
 * ``hasBaseUrl`` is whether the form's ANTHROPIC_BASE_URL field is
 * filled: the Claude-key sentences only apply to the keyed native
 * shape (an empty base URL) — with a base URL, ``auth`` and
 * ``unreachable`` keep the provider's own message. */
export function validationFailureSentence(
  t: (key: string) => string,
  i18n: { exists: (key: string) => boolean },
  code: string | undefined,
  hasBaseUrl: boolean,
  fallback: string | undefined,
): string {
  const key =
    code !== undefined && CODE_SENTENCE_KEYS[code]
      ? CODE_SENTENCE_KEYS[code]
      : !hasBaseUrl && code === 'auth'
        ? 'profiles.validationClaudeKeyRejected'
        : !hasBaseUrl && code === 'unreachable'
          ? 'profiles.validationClaudeUnreachable'
          : ''
  return key && i18n.exists(key) ? t(key) : fallback || ''
}
