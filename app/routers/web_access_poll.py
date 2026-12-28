"""Settings → Remote Control: one-time interest poll for remote web access.

The feature does not exist yet; this only counts interest. Each user
account is asked once — the answer is stored on this machine (on the
user's row), so it survives the browser and the poll is never shown to
that account again. While telemetry is off the poll is hidden and
nothing is recorded: no request leaves the machine. Answers go to
PostHog through ``telemetry.send`` with two fixed choices and the
one-way ``user_hash``; no personal data is sent.
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app import telemetry
from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.telemetry_events import TelemetryEvent

router = APIRouter(prefix='/api/web-access-poll', tags=['web-access-poll'])

# Stored per user in ``users.web_access_poll_answer``.
ANSWER_NO = 'no'
ANSWER_YES_WILLING = 'yes_willing'
ANSWER_YES_NOT_WILLING = 'yes_not_willing'
ANSWER_YES_UNKNOWN = 'yes_unknown'

# Telemetry ``willing_to_pay``: level 2 is asked only after a "want",
# so "no" (and an unanswered level 1) never has one.
_PAY_INTENT = {
    ANSWER_NO: 'not_asked',
    ANSWER_YES_WILLING: 'yes',
    ANSWER_YES_NOT_WILLING: 'no',
    ANSWER_YES_UNKNOWN: 'unknown',
}


class PollAnswer(BaseModel):
    wants: bool
    pay: bool | None = None


def canonical_answer(wants: bool, pay: bool | None) -> str:
    """The stored answer for one choice (``pay`` counts only if wants)."""
    if not wants:
        return ANSWER_NO
    if pay is True:
        return ANSWER_YES_WILLING
    if pay is False:
        return ANSWER_YES_NOT_WILLING
    return ANSWER_YES_UNKNOWN


def telemetry_properties(answer: str, user_id: str) -> dict:
    return {
        'wants_access': answer != ANSWER_NO,
        'willing_to_pay': _PAY_INTENT[answer],
        'user_hash': telemetry.user_hash(user_id),
    }


@router.get('')
async def poll_state(user: User = Depends(get_current_user)):
    """Whether this user should still be asked."""
    eligible = telemetry.is_enabled() and user.web_access_poll_answer is None
    return {'eligible': eligible}


@router.post('')
async def answer_poll(
    body: PollAnswer,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Record the user's answer once and report it as one event.

    A repeat (a second tab, the countdown plus a page-hide beacon, a
    retry) changes nothing and sends nothing: the UPDATE matches only
    a row whose answer is still NULL, so exactly one request wins the
    transition. While telemetry is off the poll is not asked, nothing
    is recorded or sent, and ``recorded`` is false so a card left open
    in another tab hides instead of thanking the user for an answer
    that was not kept.
    """
    if not telemetry.is_enabled():
        return {'ok': True, 'recorded': False}
    answer = canonical_answer(body.wants, body.pay)
    result = await db.execute(
        update(User)
        .where(
            User.id == user.id,
            User.web_access_poll_answer.is_(None),
        )
        .values(web_access_poll_answer=answer)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    if result.rowcount == 1:
        telemetry.send(
            TelemetryEvent.WEB_ACCESS_POLL_ANSWERED,
            telemetry_properties(answer, user.id),
        )
    return {'ok': True, 'recorded': True}
