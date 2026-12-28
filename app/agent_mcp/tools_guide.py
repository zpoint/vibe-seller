"""The ``guide`` tool: the playbook tree, served over MCP.

The playbooks live in ``agent/skills/vibe-seller/references/`` and are
mirrored into this package for the wheel (see
``app/agent_mcp/playbooks``). ``guide`` serves them to external agents
— the ~4% on the Claude Code plugin get them as a skill; everyone else
(Codex, Hermes, WorkBuddy, …) gets them here. That is the point of
the tool: a playbook a client can only reach through a plugin reaches
nobody on the clients that make most of the traffic. The chat bot's
dispatcher does not get ``guide``: the playbooks are written for an
agent with its own loop (a shell, ``wait_task``, setting Vibe Seller
up), and the dispatcher's rules are in its prompt and tool
descriptions.

Served from the MIRROR, never the repo tree: an installed server has
no ``agent/`` directory, and reading one source everywhere keeps the
served text identical between a checkout and an install (pinned by
``tests/unit/test_agent_mcp_guide.py``).
"""

import asyncio
import hashlib

from app.agent_mcp.playbooks import MIRROR_DIR
from app.agent_mcp.registry import schema, tool
from app.agent_mcp.support import ErrorCode, McpContext, ToolError

#: One line per topic, for the no-topic listing. Kept beside the files
#: it describes and pinned to them by the same unit test — a playbook
#: without a summary here fails CI, so the listing can never go stale.
TOPIC_SUMMARIES = {
    'reports-and-downloads': (
        'Download reports, exports and files from a store: pick the '
        'store, run the task, hand over the files.'
    ),
    'ads': (
        'Amazon advertising: audit, optimise or change campaigns; '
        'Ads API binding and the plan-first flow for changes.'
    ),
    'email-to-chat-digest': (
        'A daily/periodic email digest posted to a chat group: email '
        'account, webhook or workplace CLI, then the schedule.'
    ),
    'workplace-cli': (
        'WeCom / Feishu / DingTalk / Google Workspace: install, '
        'sign-in (QR or link), enable — full platform use from tasks.'
    ),
    'onboard-store': (
        'Add a store (name + browser backend), survive the first '
        'login, verify with a small read task.'
    ),
    'schedules': (
        'Any "every day / every Monday / monthly" request: cron, '
        'scope, auto vs plan review, and honest "will it fire".'
    ),
    'workspace-knowledge': (
        'Filing a folder of store material: store facts to the '
        "store's notes, shared know-how to knowledge/, procedures to "
        'skills, credentials to Settings — never guessed, never '
        'overwritten.'
    ),
    'answering-for-the-user': (
        'What a running task asks of you: questions, plan review, '
        'image cards — decide only what the user already said.'
    ),
    'troubleshooting': (
        'Reading errors (recoverable, next_step), stuck tasks, '
        'connection trouble, and answers that should have been tasks.'
    ),
    'status-reference': (
        'The generated table: every task and plan status, its meaning '
        'and the tools valid in it.'
    ),
}

#: The topic id of the generated status reference — the one file that
#: is not a hand-written playbook.
STATUS_REFERENCE = 'status-reference'


def _topics() -> list[dict]:
    """The topic listing: every served file with its one line."""
    topics = []
    for path in sorted(MIRROR_DIR.joinpath('references').glob('*.md')):
        topic = path.stem
        topics.append({
            'topic': topic,
            'summary': TOPIC_SUMMARIES.get(topic, ''),
        })
    return topics


def _topic_names() -> list[str]:
    """Every served topic id (the schema enum)."""
    return [
        p.stem for p in sorted(MIRROR_DIR.joinpath('references').glob('*.md'))
    ]


# The enum is the file list, read when this module is imported. The
# files are package data — fixed for the life of the process — so an
# eager list cannot go stale the way a registry-backed choice can.
_TOPIC_ENUM = _topic_names()


def guide_version() -> str:
    """A content hash of the served tree.

    The vibe-ads convention: a client can compare versions and re-read
    only when the content moved. Stable for stable content — it does
    not change when an unrelated file does.
    """
    digest = hashlib.sha256()
    for path in sorted(MIRROR_DIR.rglob('*.md')):
        digest.update(path.relative_to(MIRROR_DIR).as_posix().encode())
        digest.update(b'\0')
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


_GUIDE = (
    'The Vibe Seller playbook for a job: the whole flow as tool '
    'calls, when to ask the user, how to get the outcome, and what to '
    'do when it fails. Call with no topic to list every topic with a '
    'one-line summary; call guide(topic=...) before starting a job '
    'that matches one (reports 下载报表, ads 广告, email digests 邮件摘要, '
    'schedules 定时任务, onboarding a store 加店铺, troubleshooting 排错). '
    'Read-only. The version field is a content hash: re-read a topic '
    'when it changes.'
)


@tool(
    'guide',
    _GUIDE,
    schema({
        'topic': {
            'type': ['string', 'null'],
            'enum': _TOPIC_ENUM,
            'description': ('The playbook to read; omit to list the topics.'),
        },
    }),
    annotations={'readOnlyHint': True},
)
async def guide(ctx: McpContext, args: dict) -> dict:
    # Every read is a filesystem touch (glob, read_text, read_bytes):
    # small files, but the rule is the rule — off the event loop.
    topic = args.get('topic')
    if not topic:
        return {
            'topics': await asyncio.to_thread(_topics),
            'version': await asyncio.to_thread(guide_version),
            'note': (
                'Call guide(topic=...) with the topic that matches the '
                "user's request."
            ),
        }
    path = MIRROR_DIR / 'references' / f'{topic}.md'

    def _read() -> str:
        try:
            return path.read_text(encoding='utf-8')
        except FileNotFoundError:
            # Unreachable through the schema (the enum is the file
            # list), but a stale client enum must not 500.
            raise ToolError(
                f'No playbook named {topic!r}. Call guide with no topic '
                'to list them.',
                code=ErrorCode.NOT_FOUND,
                next_step={'tool': 'guide', 'args': {}},
            ) from None

    return {
        'topic': topic,
        'content': await asyncio.to_thread(_read),
        'version': await asyncio.to_thread(guide_version),
    }
