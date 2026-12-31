/**
 * The server did not switch the task's model: its conversation has a
 * picture and the chosen model reads text only (409,
 * `detail.code = model_cannot_see_images`). One wording for every
 * control that sends a message with a model: the reply box and the
 * task's Continue button. Null for any other error.
 */
export function switchRefusedMessage(
  e: unknown,
  t: (key: string, o?: Record<string, unknown>) => string,
): string | null {
  const detail = (e as { detail?: { code?: unknown; model?: unknown } } | null)?.detail
  return detail?.code === 'model_cannot_see_images'
    ? t('chat.switchNoImages', { model: detail.model })
    : null
}
