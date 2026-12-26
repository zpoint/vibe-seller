"""The few lines the server itself sends into a chat, each in the one
language its reader writes (``language``)."""

from typing import NamedTuple


class Line(NamedTuple):
    zh: str
    en: str

    def of(self, language: str, **values) -> str:
        line = self.zh if language == 'zh' else self.en
        return line.format(**values)


WORKING = Line(
    zh='收到，处理中…',
    en='Working on it…',
)
STILL_WORKING = Line(
    zh='还在处理，完成后发给你。',
    en='Still working, I will send it here.',
)
FAILED = Line(
    zh='这次没有处理成功，请再发一次。',
    en='That did not work, please send it again.',
)
FAILED_DETAIL = Line(
    zh='这次没有处理成功，请再发一次。\n（详情：{detail}）',
    en='That did not work, please send it again.\n(Details: {detail})',
)
NOT_BOUND = Line(
    zh='你还没有绑定账号。在 Vibe Seller 的 设置 → 远程控制 里生成绑定码，私聊发给我。',
    en=(
        'Not linked yet. Create a code in Vibe Seller under Settings → '
        'Remote Control and send it to me in a private chat.'
    ),
)
BOUND = Line(
    zh='绑定成功，可以直接说要做什么了。',
    en='Linked. Just tell me what you need.',
)
CODE_IN_GROUP = Line(
    zh='绑定码只能私聊发送。这个码已作废，请重新生成。',
    en='Codes only work in a private chat. This one is now void; make a new one.',
)
FILE_RECEIVED = Line(
    zh='收到文件：{names}。想让我做什么？',
    en='Got {names}. What should I do with it?',
)
FILE_FAILED = Line(
    zh='文件 {name} 收不下来。',
    en='I could not receive {name}.',
)
FILE_TOO_LARGE = Line(
    zh='文件 {name} 超过大小上限（{limit} MB），没有收下。',
    en='{name} is over the {limit} MB limit; I did not take it.',
)
FILES_DROPPED = Line(
    zh='一次最多保留 {limit} 个待处理文件，这些已移除，需要的话请重发：{names}',
    en=(
        'I keep at most {limit} unused files; removed, send again if needed: '
        '{names}'
    ),
)
FILE_NOT_SENT = Line(
    zh='{name} 发不过来，请到 Vibe Seller 页面下载。',
    en='I could not send {name}; download it from Vibe Seller.',
)
TASK_FAILED = Line(
    zh='任务失败了。\n{error}',
    en='The task failed.\n{error}',
)
TASK_WAITING = Line(
    zh='任务暂停了，在等条件满足，详情见 Vibe Seller。',
    en='The task is waiting; see Vibe Seller for details.',
)
ASKS = Line(
    zh='需要你回答：\n{question}\n\n{how}',
    en='It needs your answer:\n{question}\n\n{how}',
)
QUESTION_NUMBER = Line(
    zh='问题 {number}: {question}',
    en='Question {number}: {question}',
)
SEVERAL_ALLOWED = Line(
    zh='（可多选）',
    en='(you may pick several)',
)
REPLY_NUMBER = Line(
    zh='回复编号，或直接用文字回答。',
    en='Reply with the number, or in your own words.',
)
REPLY_PER_QUESTION = Line(
    zh='按问题回复编号（如「1选2，2选1」），或直接用文字回答。',
    en=(
        'Reply with a number for each question (e.g. "1: 2, 2: 1"), or in '
        'your own words.'
    ),
)
REPLY_FREELY = Line(
    zh='直接回复即可。',
    en='Just reply in your own words.',
)
PLAN_READY = Line(
    zh='计划已写好，回复同意或要改什么。\n{plan}',
    en='The plan is ready: approve it or say what to change.\n{plan}',
)
CUT_OFF = Line(
    zh='刚才那条消息处理到一半，服务重启了。请再发一次。',
    en=(
        'Vibe Seller restarted while I was on your last message, so please '
        'send it again.'
    ),
)
TASK_DONE = Line(
    zh='任务完成了。\n{result}',
    en='The task is done.\n{result}',
)
NO_CHANGE = Line(
    zh='任务还在运行，暂时没有新进展，{every}后再汇报。',
    en='Still running, nothing new yet; next update in {every}.',
)
APPROVE_PLAN = Line(
    zh='同意这个计划吗？',
    en='Approve this plan?',
)
APPROVE = Line(
    zh='同意执行',
    en='Approve',
)
CHANGE = Line(
    zh='我要修改',
    en='Change',
)
PICKED = Line(
    zh='已选择：{choice}',
    en='Selected: {choice}',
)
PRESS_FOR_ABOVE = Line(
    zh='按上面的编号点按钮',
    en='Press the number listed above',
)
CARD_EXPIRED = Line(
    zh='这张卡片已经失效，请直接用文字回复。',
    en='This card is no longer active; reply in your own words.',
)
CARD_NOT_YOURS = Line(
    zh='这张卡片只能由发起任务的人点击。',
    en='Only the person whose task it is can use these buttons.',
)
CHAT_LIMIT = Line(
    zh='现在同时聊天的人数已达上限，请稍后再发一次。',
    en='The chat limit is reached; please send it again shortly.',
)
CONFIRM_RETRY_ASK = Line(
    zh='重跑「{title}」会清空它上次的文件和记录，确认吗？',
    en=(
        'Running "{title}" again clears its earlier files and record. Go ahead?'
    ),
)
RETRY_YES = Line(
    zh='确认重跑',
    en='Re-run',
)
RETRY_NO = Line(
    zh='取消',
    en='Cancel',
)
CONFIRM_BY_TEXT = Line(
    zh='回复「确认」重跑，回复其他则取消。',
    en='Reply "confirm" to run it again; anything else cancels.',
)
RETRY_STARTED = Line(
    zh='已重新开始。',
    en='It is running again.',
)
RETRY_CANCELLED = Line(
    zh='已取消。',
    en='Cancelled.',
)
RETRY_FAILED = Line(
    zh='没能重跑：{error}',
    en='I could not run it again: {error}',
)
VOICE_NOT_READ = Line(
    zh='这里不读取语音消息，请发文字，或用聊天软件自带的语音转文字。',
    en=(
        'Voice messages are not read here. Please send text, or use your '
        "chat app's speech-to-text."
    ),
)


def numbered(labels) -> list[str]:
    """Options as lines. A full-width bracket after the number: "1. x" and
    "1) x" are markdown lists, whose numbers some clients drop, leaving
    buttons 1/2/3 matching nothing."""
    return [f'{number}）{label}' for number, label in enumerate(labels, 1)]


#: A scheduled turn the model service failed; ``reason`` is the sentence
#: for its category.
JOB_FAILED = Line(
    zh=(
        '定时跟进这次没跑成：{reason}\n'
        '跟进还在，到点会再试；同样的问题 6 小时内不重复提醒。'
    ),
    en=(
        'A scheduled follow-up did not run: {reason}\n'
        'It stays scheduled and tries again; I will not repeat this same '
        'problem for 6 hours.'
    ),
)
#: Why scheduled follow-ups ended.
JOBS_SETTINGS = Line(
    zh='AI 或机器人设置改过了',
    en='the AI or bot settings changed',
)
JOBS_LOST = Line(
    zh='之前的对话没能恢复',
    en='the earlier conversation could not be restored',
)
JOBS_STOPPED = Line(
    zh='{reason}，这个聊天里的定时跟进已停止：\n{jobs}\n要继续的话，回复“继续跟进”。',
    en=(
        'Scheduled follow-ups in this chat have stopped because {reason}:'
        '\n{jobs}\nReply "keep following" to set them up again.'
    ),
)
