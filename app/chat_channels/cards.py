"""Questions and plan approvals shown with buttons.

A card is remembered by the server: whose it is, in which chat, and what
the task was waiting for when it went out. A click counts once, from that
person, while the task still waits for it; then it is handled exactly as
if they had typed the button's label. Typing always works too, so a card
lost with a restart costs nothing but the button.
"""

from collections import OrderedDict
from dataclasses import dataclass, replace
import logging
import unicodedata
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.chat_channels import texts
from app.chat_channels.base import Card, ChatAdapter, Inbound
from app.chat_channels.delivery import post, post_card
from app.chat_channels.watch import Family, family, titled
from app.models.chat_channel import ChatBinding, ChatWatch
from app.models.task import Task
from app.question_park import pending_question_for

logger = logging.getLogger(__name__)

#: ``SentCard.key`` of a card confirming that a task runs again.
CONFIRM_RETRY = 'confirm-retry'
#: More options than this go out as a numbered list.
MAX_CHOICES = 6
_KEPT = 500


@dataclass
class SentCard:
    card: Card
    platform: str
    chat_id: str
    #: The binding whose user may answer by clicking.
    binding_id: str
    task_id: str
    task_title: str
    #: ``Family.key`` when sent: the click is stale once it changed.
    key: str
    used: bool = False
    #: The option index the click that used the card chose.
    chosen: int | None = None


def _width(text: str) -> int:
    """Columns *text* takes (East Asian wide characters take two)."""
    return sum(
        2 if unicodedata.east_asian_width(c) in ('W', 'F') else 1 for c in text
    )


def new_card(title: str, text: str, choices: list[str], language: str) -> Card:
    return Card(
        id=uuid.uuid4().hex,
        title=title,
        text=text,
        choices=tuple(choices),
        buttons=tuple(choices),
        language=language,
    )


def fitted(card: Card, adapter: ChatAdapter) -> tuple[Card, bool]:
    """*card* as this platform can show it readably, and whether the full
    numbered list must be sent as a message before it.

    Captions too wide for a button become numbers, with the options
    listed in the body; a body too long for the card is left to the
    message.
    """
    width = adapter.button_width(len(card.choices))
    numbers = any(_width(c) > width for c in card.choices)
    body = card.text
    if numbers:
        body = '\n'.join([body, *texts.numbered(card.choices)])
        card = replace(
            card,
            buttons=tuple(str(n) for n in range(1, len(card.choices) + 1)),
        )
    if len(body) > adapter.card_text_chars:
        return replace(card, text=texts.PRESS_FOR_ABOVE.of(card.language)), True
    return replace(card, text=body), False


def card_for(found: Family, language: str) -> Card | None:
    """The card for what *found* asks, when buttons can express it: one
    single-choice question, or a plan to approve."""
    task = found.subject
    if found.key.startswith('planned:'):
        return new_card(
            task.title,
            texts.APPROVE_PLAN.of(language),
            [texts.APPROVE.of(language), texts.CHANGE.of(language)],
            language,
        )
    if not found.key.startswith('question:'):
        return None
    pending = pending_question_for(task.id, task) or {}
    questions = pending.get('questions') or []
    if len(questions) != 1 or not isinstance(questions[0], dict):
        return None
    if questions[0].get('multiSelect'):
        return None
    choices = [
        str(o.get('label', '') if isinstance(o, dict) else o).strip()
        for o in questions[0].get('options') or []
    ]
    if not 0 < len(choices) <= MAX_CHOICES or not all(choices):
        return None
    question = str(questions[0].get('question', '')).strip()
    return new_card(task.title, question, choices, language)


async def click_refusal(
    db: AsyncSession,
    platform: str,
    message: Inbound,
    binding: ChatBinding,
    sent: SentCard | None,
    language: str,
) -> str:
    """Why this click does not count; '' when it does."""
    if (
        sent is None
        or sent.used
        or sent.platform != platform
        or sent.chat_id != message.chat_id
        or not 0 <= message.picked.choice < len(sent.card.choices)
    ):
        return texts.CARD_EXPIRED.of(language)
    if binding.id != sent.binding_id:
        return texts.CARD_NOT_YOURS.of(language)
    if sent.key == CONFIRM_RETRY:
        return ''  # once and expiry are ``confirm``'s
    task = await db.get(Task, sent.task_id)
    if task is None or (await family(db, task)).key != sent.key:
        return texts.CARD_EXPIRED.of(language)
    return ''


class CardBook:
    """The cards sent and not yet forgotten."""

    def __init__(self):
        self._cards: OrderedDict[str, SentCard] = OrderedDict()

    def add(self, sent: SentCard) -> None:
        self._cards[sent.card.id] = sent
        while len(self._cards) > _KEPT:
            self._cards.popitem(last=False)

    def get(self, card_id: str) -> SentCard | None:
        return self._cards.get(card_id)

    def clear(self) -> None:
        self._cards.clear()


async def send_report(
    book: CardBook,
    adapter: ChatAdapter,
    watch: ChatWatch,
    found: Family,
    answer: str,
    language: str,
) -> str:
    """Send a report, with buttons where the platform has them.

    A question that fits a card is the card alone; a plan is sent in
    full first, the card only approves it. Returns the line saying what
    reached the chat, for its "already sent" note: the text that went
    out, or — a question shown only as a card — the card's own words.
    """
    card = card_for(found, language)
    listed = True
    if card is not None:
        card, listed = fitted(card, adapter)
        listed = listed or found.key.startswith('planned:')
    if listed:
        await post(adapter, watch.chat_id, watch.is_group, answer)
    if card is None:
        return answer
    book.add(
        SentCard(
            card=card,
            platform=adapter.platform,
            chat_id=watch.chat_id,
            binding_id=watch.binding_id,
            task_id=found.subject.id,
            task_title=found.subject.title,
            key=found.key,
        )
    )
    shown = False
    try:
        shown = await post_card(adapter, watch.chat_id, watch.is_group, card)
    except Exception as error:
        logger.warning('%s card not sent: %s', adapter.platform, error)
    if not shown and not listed:
        await post(adapter, watch.chat_id, watch.is_group, answer)
    if listed or not shown:
        return answer
    return titled(
        found.subject, f'asked on a card with answer buttons: {card.text}'
    )
