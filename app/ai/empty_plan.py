"""An ExitPlanMode that carries no plan text is refused, never saved.

Claude Code reads the plan from the session's plan file and hands it to
the permission request as ``input['plan']``; a model may instead pass it
in that field itself. When neither happened (no plan file was written,
or it is blank), the request arrives with no plan at all — e.g. only the
deprecated ``allowedPrompts``. Saving that would put an EMPTY plan up
for review: a person could approve it, and a schedule would then be
``ready`` with nothing to run.

Like every check it is one round, and it shares the planning phase's
single "deliver a plan" round with the turn-end nudge
(``_TurnLifecycleMixin._nudge_for_plan``):

- the first empty call is refused naming what is missing;
- after that, a planning session is told to stop: its turn ends with no
  plan and the run fails as a plan that was never delivered
  (``_settle_missing_plan``; a schedule's planner fails the schedule's
  planning with ``no_plan``);
- an executing session (a re-plan) keeps the plan already approved.
"""

EMPTY_PLAN_REFUSAL = (
    'Your ExitPlanMode call carried no plan, so there is nothing to '
    'review or carry out. Write your complete plan to your plan file '
    '(or, if this session has none, put it in the `plan` field), then '
    'call ExitPlanMode again.'
)

EMPTY_PLAN_FINAL = (
    'Again no plan was submitted, so this planning run ends without '
    'one. Stop here.'
)

EMPTY_REPLAN_KEPT = (
    'Again no plan was submitted; the plan already approved stands. '
    'Carry on with it.'
)


def empty_plan_reply(*, already_asked: bool, executing: bool) -> str:
    """The deny message for an ExitPlanMode with no plan text."""
    if not already_asked:
        return EMPTY_PLAN_REFUSAL
    return EMPTY_REPLAN_KEPT if executing else EMPTY_PLAN_FINAL
