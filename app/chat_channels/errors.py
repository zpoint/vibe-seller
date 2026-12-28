"""The product's sentence for an AI error, reused by the chat channels.

The web UI renders a failed task's sentence from
``frontend/src/i18n/locales/{zh,en}/translation.json`` under
``tasks.error_<category>`` (TaskErrorNote). A chat turn must say the same
thing about the same failure — and it cannot ask the model to word it,
because the model is what failed. The install has no frontend locale
files at runtime, so the sentences are mirrored here;
``tests/unit/test_chat_errors.py`` fails when they drift from the locale
files.
"""

import re

from app.chat_channels import texts
from app.errors import terminal_error_category

#: Mirrors ``tasks.error_<category>`` in both locale files, for the
#: categories an AI service failure can produce.
AI_ERRORS: dict[str, texts.Line] = {
    'rate_limit': texts.Line(
        zh='API 请求频率超限，请稍等后重试。',
        en='API rate limit reached. Please wait a moment and retry.',
    ),
    'auth_failed': texts.Line(
        zh='API 认证失败，请在「设置 → AI」检查或更换 API 密钥。',
        en=(
            'API authentication failed. Check or replace your API key in '
            'Settings → AI.'
        ),
    ),
    'connection_failed': texts.Line(
        zh='连不上 AI 服务。请到「设置 → AI」检查服务地址，或检查网络后重试。',
        en=(
            "Can't reach the AI service. Check the service address in "
            'Settings → AI, or check your network and try again.'
        ),
    ),
    'claude_not_logged_in': texts.Line(
        zh=(
            '这台电脑还没有登录 Claude，任务跑不起来。最简单的办法：到'
            '「设置 → AI」添加一家 AI 服务商（比如 DeepSeek），不需要 '
            'Claude 账号。'
        ),
        en=(
            'Claude is not logged in on this computer, so the task cannot '
            'run. The simplest fix: add an AI provider in Settings → AI '
            '(DeepSeek is a good choice) — no Claude account needed.'
        ),
    ),
    'billing_error': texts.Line(
        zh='AI 服务账户余额不足或欠费，请到服务商后台充值或查看账单。',
        en=(
            'Your AI service account is out of credit or has a billing '
            "problem. Top up or check billing on the provider's site."
        ),
    ),
    'overloaded': texts.Line(
        zh='API 当前过载，请稍后再试。',
        en='API is overloaded. Please try again later.',
    ),
    'server_error': texts.Line(
        zh='API 服务器错误，请稍后重试。',
        en='API server error. Please try again later.',
    ),
    'invalid_request': texts.Line(
        zh='AI 服务拒绝了这次请求，请到「设置 → AI」检查模型和 API 密钥。',
        en=(
            'The AI service rejected the request. Check the model and API '
            'key in Settings → AI.'
        ),
    ),
    'max_tokens': texts.Line(
        zh='响应内容过长，请尝试更简单的任务。',
        en='Response was too long. Try a simpler task.',
    ),
    'unknown': texts.Line(
        zh='发生了未知的 API 错误。',
        en='An unexpected API error occurred.',
    ),
    'context_limit': texts.Line(
        zh=(
            '对话内容超出了这个 AI 模型一次能读的长度。请新建任务，或换一个'
            '上下文更长的模型。'
        ),
        en=(
            'The conversation grew past what this AI model can read at once. '
            'Start a new task, or pick a model with a larger context.'
        ),
    ),
    'agent_loop': texts.Line(
        zh='AI 一直在重复同样的操作，已自动停止，请重试。',
        en=(
            'The AI kept repeating the same steps and was stopped '
            'automatically. Please retry.'
        ),
    ),
}

#: Categories with no sentence of their own: the generic line plus the
#: short provider message is what the user sees.
_UNWORDED = frozenset({'unknown'})

#: Longest provider detail a chat message carries.
DETAIL_MAX = 240

#: Shapes that can be a credential and must never reach a chat. Replaced
#: with ``***`` where the surrounding text is still useful.
_SECRET_PATTERNS = (
    # Common key/token prefixes (sk-…, vst_…, …) and bearer headers.
    (
        re.compile(
            r'\b(?:sk|vst|pk|ak|key|token)[-_][A-Za-z0-9._-]{6,}\b',
            re.IGNORECASE,
        ),
        '***',
    ),
    (
        re.compile(r'\bBearer\s+[A-Za-z0-9._~+/=-]+', re.IGNORECASE),
        'Bearer ***',
    ),
    # JSON / query / header style key=value or "api_key": "...".
    (
        re.compile(
            r'((?:api[_-]?key|token|secret|authorization|key)"?\s*[:=]\s*"?)[^"\s,}&]+',
            re.IGNORECASE,
        ),
        r'\1***',
    ),
    # Long opaque tokens (hex or base64-ish).
    (re.compile(r'\b[A-Fa-f0-9]{32,}\b'), '***'),
    (re.compile(r'\b[A-Za-z0-9+/_-]{40,}={0,2}\b'), '***'),
)


def category(stored: str | None, text: str | None) -> str | None:
    """The product's category for a failure: the stored one when it is
    specific, else classified from the text by the shared classifier."""
    return terminal_error_category(stored, text or '')


def sentence(value: str | None, language: str) -> str | None:
    """The localized sentence for *value*, or None when it has none."""
    if not value or value in _UNWORDED:
        return None
    line = AI_ERRORS.get(value)
    return line.of(language) if line else None


def safe_detail(text: str | None, limit: int = DETAIL_MAX) -> str:
    """A short provider message with credential shapes removed."""
    clean = ' '.join((text or '').split())
    for pattern, replacement in _SECRET_PATTERNS:
        clean = pattern.sub(replacement, clean)
    if len(clean) > limit:
        clean = f'{clean[:limit].rstrip()}…'
    return clean


#: Failures that stay until the user fixes their AI service.
_ACCOUNT = frozenset({
    'auth_failed',
    'billing_error',
    'claude_not_logged_in',
    'connection_failed',
    'invalid_request',
})


def account_problem(value: str | None, language: str) -> str | None:
    """The sentence for a failure of a turn the user did not send (a
    notice wording turn), or None: nothing of theirs failed, so only what
    they have to fix is worth saying."""
    return sentence(value, language) if value in _ACCOUNT else None


def turn_failure(
    value: str | None, language: str, detail: str | None = None
) -> str:
    """What a chat turn says when it failed: the category's sentence;
    an unknown one keeps the generic line plus the short provider
    message."""
    found = sentence(value, language)
    if found:
        return found
    clean = safe_detail(detail)
    if clean:
        return texts.FAILED_DETAIL.of(language, detail=clean)
    return texts.FAILED.of(language)
