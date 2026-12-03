"""Gate: proposed and executed ad changes obey the store's rules.

Reads the fixed-header TSVs (``ad_tables``), never the report prose.
One round, like every check (``task_submission.apply_round``): refused
once, then through with caveats. Execution that differs from the
approval, and an unreadable table, are *contradictions*: also marked
with a banner at the top of the result.

1. **Owner rules on CHANGES.tsv** — thresholds from ``ad_rules``
   (store notes override the defaults), judged on what an ``audit``
   recommends. A change the USER named (``kind="change"``) is their
   decision, not a recommendation: the thresholds do not apply to those
   rows, only what the columns themselves say (a real action word, a
   target bid where a bid belongs, a row that moves the way its action
   says). Every other phase is judged in full.
   - no ``lower`` while ACOS is under ``acos_no_lower`` (or ROAS above
     its equivalent) — cutting a converting keyword throws away profit;
   - a new bid not below ``cpc * cpc_floor_multiplier`` — under the
     price it already clears, the auction stops serving it (the live
     ``1.30 → 0.05`` class);
   - no bare ``hold`` on a row with ROAS above ``scale_roas`` — a proven
     winner is raised, or the reason says why not;
   - nothing but ``hold`` on a target changed within
     ``change_cooldown_days`` — yesterday's move has not produced data
     yet. The record of a change is the store ``CHANGE_LOG.tsv``,
     written by ``vibe_seller_sync_ad_tables``.
2. **investigate proposes nothing** — a phase declared read-only owes no
   coverage, so it may not hand out decisions.
3. **Execution matches the approval** — every EXECUTION_LOG.tsv row is
   an approved CHANGES.tsv row (frozen when the task declared
   ``execute``, so it cannot be edited mid-execution) and bids within
   0.01 (the live ``1.30 → 11.3`` 10x overspend). What the browser
   actually serves is no longer cross-checked against a data file the
   agent edits: the agent cannot write the store tables at all, and
   the log is the record.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
import shutil

from app.ai import ad_declaration
from app.ai.stop_gates import GateDeny
from app.ai.stop_gates.ad_rules import DEFAULT_RULES
from app.ai.stop_gates.ad_tables import (
    ACTIONS,
    BID_ACTIONS,
    CHANGE_COLUMNS,
    CHANGES_FILE,
    EXECUTION_COLUMNS,
    EXECUTION_LOG_FILE,
    TASK_TARGET_COLUMNS,
    TASK_TARGETS_FILE,
    change_key,
    number,
    read_change_log,
    read_store_targets,
    read_table,
)
from app.ai.stop_gates.ad_task import (
    child_task_ids,
    parent_task_id,
    store_slug_for,
    task_dir,
)
from app.config import DATA_DIR
from app.models.ad_declaration import KIND_EXECUTE, KIND_INVESTIGATE

GATE_NAME = 'ad_changes'
APPROVED_DIR = DATA_DIR / 'approved_changes'
BID_TOLERANCE = 0.01


@dataclass(frozen=True)
class AdTables:
    """The tables a check judges against, read once per check:
    this task's TARGETS.tsv rows (``task_targets``), the store's
    current tables (``store_targets`` / ``change_log``, written by the
    sync), and the store slug (``None`` for a store-less task —
    nothing to check against, and the sync nudge stays quiet)."""

    task_targets: tuple[dict, ...] = ()
    store_targets: tuple[dict, ...] = ()
    change_log: tuple[dict, ...] = ()
    slug: str | None = None


def load_tables(task_id: str) -> AdTables:
    """Read the task's and the store's tables once (blocking).

    An unreadable table reads as absent — the sync that owns it
    reports the problem to the agent, and a check never fails on a
    file it cannot parse.
    """
    task_t = read_table(
        task_dir(task_id) / TASK_TARGETS_FILE, TASK_TARGET_COLUMNS
    )
    slug = store_slug_for(task_id)
    task_targets = (
        task_t.rows if task_t is not None and not task_t.error else ()
    )
    store_targets: tuple[dict, ...] = ()
    change_log: tuple[dict, ...] = ()
    if slug:
        targets_t = read_store_targets(slug)
        log_t = read_change_log(slug)
        if not targets_t.error:
            store_targets = targets_t.rows
        if not log_t.error:
            change_log = log_t.rows
    return AdTables(
        task_targets=task_targets,
        store_targets=store_targets,
        change_log=change_log,
        slug=slug,
    )


def _same_target(a: dict, b: dict) -> bool:
    """Whether two rows name the same keyword/target.

    The ad group may be blank on one side (a keyword in a single ad
    group needs none, and the drilled TSV usually records it): a blank
    then matches any. Callers that must not guess WHICH copy use
    ``_matched`` instead — a blank names one only while the target sits
    in one ad group.
    """
    ka, kb = _key(a), _key(b)
    if (ka[0], ka[2], ka[3]) != (kb[0], kb[2], kb[3]):
        return False
    return not ka[1] or not kb[1] or ka[1] == kb[1]


def _key(row: dict) -> tuple[str, str, str, str]:
    return (
        row.get('campaign_id', ''),
        row.get('ad_group', '').lower(),
        row.get('target', '').lower(),
        row.get('match_type', '').lower(),
    )


def _campaign_rows(
    ctx: AdTables | None, row: dict, where: dict | None = None
) -> tuple[dict, ...]:
    """The rows that locate *row*'s target, if any table holds them.

    This task's ``TARGETS.tsv`` is the authority for a campaign this
    run drilled; a campaign it did not drill — an ``execute`` or
    ``change`` task has no drill of its own — comes from the store
    ``TARGETS.tsv``. ``where`` locates the campaign for *row*: an
    EXECUTION_LOG row (and a store row) carries no platform/country,
    so it is found through the row it is matched against. Neither
    side carrying a platform means there is nothing to count.
    """
    if ctx is None:
        return ()
    at = next((r for r in (where, row) if r and r.get('platform')), None)
    if at is None:
        return ()
    cid = at.get('campaign_id') or row.get('campaign_id', '')
    plat = at.get('platform', '').strip().lower()
    country = at.get('country', '').strip().lower()

    def in_campaign(rows: tuple[dict, ...]) -> list[dict]:
        return [
            t
            for t in rows
            if t.get('campaign_id', '') == cid
            and t.get('platform', '').strip().lower() == plat
            and t.get('country', '').strip().lower() == country
        ]

    rows = in_campaign(ctx.task_targets) or in_campaign(ctx.store_targets)
    key = _key(row)
    return tuple(t for t in rows if _key(t)[2:] == key[2:])


def _ad_group_count(rows) -> int:
    """How many distinct ad groups the rows span.

    The blank-ad_group rule is about GROUPS — "a blank names one only
    while the target sits in one ad group" — never about rows: a
    duplicate row for the same target (a capture artefact the sync
    collapses) must not make a blank look ambiguous, or a correctly
    applied change reads as "not approved".
    """
    return len({r.get('ad_group', '').lower() for r in rows})


def _matched(ctx: AdTables | None, a: dict, b: dict) -> bool:
    """``_same_target``, but a blank ad_group names one copy only.

    One keyword can sit in several ad groups of a campaign, and a blank
    then names none of them: which copy it means has to be said (the
    same rule ``ads_bulk --from-changes`` enforces). With no rows for
    the campaign there is nothing to count, so a blank matches as it
    always did — otherwise a correctly applied change read as "not
    approved". The other side locates the campaign for a blank that
    has no platform/country of its own (an executed row).
    """
    if not _same_target(a, b):
        return False
    if _key(a)[1] and _key(b)[1]:
        return True
    blank, other = (a, b) if not _key(a)[1] else (b, a)
    return _ad_group_count(_campaign_rows(ctx, blank, other)) <= 1


def _label(row: dict) -> str:
    return (
        f'{row.get("campaign_id")} / {row.get("target")} '
        f'({row.get("match_type") or "-"})'
    )


# ── approval snapshot ───────────────────────────────────────────────


def approved_path(task_id: str) -> Path:
    """The current (latest) approval of *task_id*."""
    return APPROVED_DIR / f'{task_id}.tsv'


def _earlier_approvals(task_id: str) -> list[Path]:
    """Approvals this task already executed under, oldest first."""
    found = []
    for p in APPROVED_DIR.glob(f'{task_id}.*.tsv'):
        n = p.name[len(task_id) + 1 : -len('.tsv')]
        if n.isdigit():
            found.append((int(n), p))
    return [p for _, p in sorted(found)]


def approval_files(task_id: str) -> list[Path]:
    """Every approval this task's EXECUTION_LOG may be held to."""
    current = approved_path(task_id)
    return _earlier_approvals(task_id) + ([current] if current.exists() else [])


def unfrozen_changes(task_id: str) -> list[dict]:
    """Changes an ``execute`` would freeze that no earlier freeze holds.

    Blocking (reads TSVs). The non-hold rows of the CHANGES.tsv the
    execution works from, less those already approved under an earlier
    freeze at the same action and bid.
    """
    src = _changes_source(task_id)
    table = read_table(src, CHANGE_COLUMNS) if src else None
    if table is None or table.error:
        return []
    frozen: list[dict] = []
    for f in approval_files(task_id):
        t = read_table(f, CHANGE_COLUMNS)
        if t is not None and not t.error:
            frozen.extend(t.rows)
    ctx = load_tables(task_id)

    def held(row: dict) -> bool:
        for a in frozen:
            if a['action'].lower() != row['action'].lower():
                continue
            if not _matched(ctx, a, row):
                continue
            want, got = number(row.get('target_bid')), number(a['target_bid'])
            if want is None or (
                got is not None and abs(want - got) <= BID_TOLERANCE
            ):
                return True
        return False

    return [
        r for r in table.rows if r['action'].lower() != 'hold' and not held(r)
    ]


def declined_earlier(task_id: str, rows: list[dict]) -> list[dict]:
    """The *rows* an earlier freeze held as ``hold`` — declined then.

    Blocking (reads the approval files).
    """
    held: list[dict] = []
    for f in approval_files(task_id):
        t = read_table(f, CHANGE_COLUMNS)
        if t is not None and not t.error:
            held.extend(r for r in t.rows if r['action'].lower() == 'hold')
    ctx = load_tables(task_id)
    return [r for r in rows if any(_matched(ctx, h, r) for h in held)]


def remove_approvals(task_id: str) -> None:
    """Drop every approval frozen for *task_id* (blocking)."""
    for path in approval_files(task_id):
        path.unlink(missing_ok=True)


def _changes_source(task_id: str) -> Path | None:
    """The CHANGES.tsv an execution works from: this task's or the
    nearest ancestor's (an execution task spawned from an audit)."""
    seen: set[str] = set()
    cur: str | None = task_id
    while cur and cur not in seen and len(seen) < 5:
        seen.add(cur)
        p = task_dir(cur) / CHANGES_FILE
        if p.exists():
            return p
        cur = parent_task_id(cur)
    return None


def freeze_approved_changes(task_id: str) -> Path | None:
    """Copy the CHANGES.tsv execution starts from out of the agent's reach.

    Called when the task declares ``execute``, which takes a new user
    message: the user has just said what to apply, and the agent has
    brought ``CHANGES.tsv`` in line with it — including a value the user
    amended ("do it, but at 1.35"). Freezing at the audit instead held
    execution to the audit's proposal, and the gate then steered the
    agent into moving a live bid the user had set to a value they had
    overruled. From here on, editing ``CHANGES.tsv`` changes nothing.

    With no ``CHANGES.tsv`` to start from, the current freeze is removed,
    so a new execution can never be checked against a stale approval. A
    freeze that changes were already executed under is kept beside the
    new one: the log still holds those changes, and the user approved
    them (a second approval in the same task made the first round's
    logged changes read as unapproved).
    """
    dest = approved_path(task_id)
    if dest.exists() and execution_logged(task_id):
        n = len(_earlier_approvals(task_id)) + 1
        dest.rename(APPROVED_DIR / f'{task_id}.{n}.tsv')
    src = _changes_source(task_id)
    if src is None:
        dest.unlink(missing_ok=True)
        return None
    APPROVED_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    return dest


def execution_logged(task_id: str) -> bool:
    """True once this task's EXECUTION_LOG.tsv records a change."""
    return bool(_execution_rows(task_id))


def _execution_rows(task_id: str) -> tuple[dict, ...]:
    """The changes recorded in one task's EXECUTION_LOG.tsv."""
    table = read_table(
        task_dir(task_id) / EXECUTION_LOG_FILE, EXECUTION_COLUMNS
    )
    if table is None or table.error:
        return ()
    return table.rows


def family_execution_rows(task_id: str) -> tuple[dict, ...]:
    """This task's EXECUTION_LOG rows plus its children's.

    A parent audit's execution child writes its log in its own dir; the
    parent's own dir has no record of it. A row any of them logged is
    a change that really happened, so a proposal it matches is no
    longer a proposal.
    """
    rows = _execution_rows(task_id)
    for child in child_task_ids(task_id):
        rows += _execution_rows(child)
    return rows


def approved_summary(task_id: str) -> list[str]:
    """The frozen approval's changes, one line each (holds left out).

    Returned to the agent when it declares ``execute``, so a freeze that
    does not match what the user approved is visible before any change
    is made, while it can still be corrected by declaring again.
    """
    path = find_approved(task_id)
    table = read_table(path, CHANGE_COLUMNS) if path else None
    if not table or table.error:
        return []
    return [
        f'{r["campaign_id"]} / {r["target"]} ({r["match_type"]}): '
        f'{r["action"]} {r.get("current_bid") or "-"} -> '
        f'{r.get("target_bid") or "-"}'
        for r in table.rows
        if r['action'].lower() != 'hold'
    ]


def find_approved(task_id: str) -> Path | None:
    """The approval frozen when this task's execution started."""
    p = approved_path(task_id)
    return p if p.exists() else None


def approved_bid_values(task_id: str) -> frozenset[float] | None:
    """Every ``target_bid`` the frozen approvals hold for *task_id*.

    ``None`` when nothing is frozen or an approval cannot be read —
    callers treat "no approval" as "nothing to check against", never as
    "deny": ``check`` reconciles the execution log against the approval
    at the result, and an unreadable file reports there, not mid-flight.

    Blocking (reads TSVs): the mid-flight bid guard calls this off the
    event loop, in the rare command that types a bid.
    """
    files = approval_files(task_id)
    if not files:
        return None
    bids: set[float] = set()
    for f in files:
        table = read_table(f, CHANGE_COLUMNS)
        if table is None or table.error:
            return None
        for row in table.rows:
            value = number(row.get('target_bid'))
            if value is not None:
                bids.add(value)
    return frozenset(bids)


# ── checks ──────────────────────────────────────────────────────────


def _recently_applied(
    ctx: AdTables | None, row: dict, cooldown_days: float
) -> str | None:
    """``applied_at`` of the target's last change if inside the window.

    The record is the store ``CHANGE_LOG.tsv``, matched with
    ``_same_target``: a change the cooldown can see is one the sync
    wrote there, never text the agent could stamp itself.
    """
    if ctx is None or cooldown_days <= 0:
        return None
    now = datetime.now(UTC)
    best = None
    best_when: datetime | None = None
    for t in ctx.change_log:
        if not _same_target(t, row):
            continue
        try:
            when = datetime.fromisoformat(t.get('applied_at', ''))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        if (now - when).total_seconds() < cooldown_days * 86400:
            if best_when is None or when > best_when:
                best, best_when = t.get('applied_at', ''), when
    return best


def _drilled(ctx: AdTables | None, row: dict) -> dict | None:
    """The target's row in a targets table, if any table holds it.

    A blank ad_group is resolved only while the target sits in one ad
    GROUP (distinct groups, not rows — a duplicate row for the same
    target is a capture artefact, not ambiguity); in several the lookup
    gives up, so the proposal is judged on its own numbers instead of
    one copy's.
    """
    rows = _campaign_rows(ctx, row)
    if not _key(row)[1] and _ad_group_count(rows) > 1:
        return None
    for t in rows:
        if _same_target(t, row):
            return t
    return None


def _evidence(ctx: AdTables | None, row: dict) -> dict:
    """The numbers a proposal is judged on.

    Each one comes from a targets table row when it has the number,
    and only otherwise from the copy the proposal carries — the copy
    is what a mistaken or motivated row gets wrong (observed class: a
    ``lower 1.30 → 0.05`` with blank metrics skipped every check).
    CPC from a targets row is spend / clicks.
    """
    t = _drilled(ctx, row) or {}
    spend, clicks = number(t.get('spend')), number(t.get('clicks'))
    drilled_cpc = spend / clicks if spend is not None and clicks else None

    def pick(drilled, proposed):
        return drilled if drilled is not None else proposed

    return {
        'acos': pick(number(t.get('acos')), number(row.get('acos'))),
        'roas': pick(number(t.get('roas')), number(row.get('roas'))),
        # A proposal's own CPC of 0 is no evidence (it would void the
        # floor); a targets row with no clicks has none either.
        'cpc': pick(drilled_cpc, number(row.get('cpc')) or None),
        'bid': pick(number(t.get('bid')), number(row.get('current_bid'))),
    }


def rule_violations(
    rows: tuple[dict, ...],
    rules: dict,
    ctx: AdTables | None,
    logged: tuple[dict, ...] = (),
    *,
    store_rules: bool = True,
) -> list[str]:
    """Owner rules on proposed changes.

    ``store_rules=False`` keeps only what the typed contract says: a
    known action word, a bid change with a target bid, and a row that
    does what its action says. Use it for a value the USER named
    (``kind="change"``) — the defaults below judge a recommendation the
    agent derived, never a number the user wrote, and demanding the
    ACOS/CPC evidence they feed is what made a one-row instruction
    compute a whole audit.

    *logged* are the EXECUTION_LOG rows that can back a row this task
    did not execute itself — its own plus its children's (an audit
    whose execution child applied the change). A row any of them
    records is no longer a proposal: the store TARGETS row now carries
    the new bid, so judging it again would compare the change with
    itself.
    """
    acos_floor = rules['acos_no_lower']
    roas_equiv = 100.0 / acos_floor if acos_floor else None
    out = []
    for row in rows:
        if any(_matched(ctx, row, d) for d in logged):
            # Already executed — by this task or an execution child of
            # it: no longer a proposal, and the store TARGETS row now
            # carries the new bid, so judging it again would compare
            # the change with itself.
            continue
        action = row['action'].lower()
        if action not in ACTIONS:
            out.append(
                f'{_label(row)}: action "{row["action"]}" — use one of '
                f'{" / ".join(ACTIONS)}'
            )
            continue
        ev = _evidence(ctx, row) if action != 'hold' else {}
        if action == 'hold':
            ev = {
                'acos': number(row.get('acos')),
                'roas': number(row.get('roas')),
            }
        acos, roas = ev.get('acos'), ev.get('roas')
        cpc, target = ev.get('cpc'), number(row.get('target_bid'))
        if action in BID_ACTIONS and store_rules:
            # Without the numbers the owner rules cannot be applied, and
            # a proposal that skips them is the one that must not pass.
            missing = [
                name
                for name, value in (
                    ('ACOS or ROAS', acos if acos is not None else roas),
                    # The floor only bounds a cut; a raise (often on a
                    # target with no clicks yet) needs no CPC.
                    ('CPC', cpc if action == 'lower' else 0.0),
                )
                if value is None
            ]
            if missing:
                out.append(
                    f'{_label(row)}: {action} with no {" / ".join(missing)} '
                    f'in its campaign TSV or CHANGES.tsv — the store rules cannot be checked'
                )
        if action in BID_ACTIONS:
            current = ev.get('bid')
            if (
                current is not None
                and target is not None
                and (
                    (action == 'raise' and target <= current)
                    or (action == 'lower' and target >= current)
                )
            ):
                out.append(
                    f'{_label(row)}: {action} from {current:g} to '
                    f'{target:g} goes the other way'
                )
        # A pause throws away the same converting traffic a cut would.
        if (
            store_rules
            and action in ('lower', 'pause')
            and (
                (acos is not None and acos < acos_floor)
                or (
                    acos is None
                    and roas is not None
                    and roas_equiv
                    and roas > roas_equiv
                )
            )
        ):
            out.append(
                f'{_label(row)}: {action} with ACOS '
                f'{"-" if acos is None else f"{acos:g}"} / ROAS '
                f'{"-" if roas is None else f"{roas:g}"} — under '
                f'{acos_floor:g}% ACOS '
                'a target is only raised or held'
            )
        if action in BID_ACTIONS:
            if target is None:
                out.append(f'{_label(row)}: {action} without a target_bid')
            elif store_rules and cpc is not None:
                floor = cpc * rules['cpc_floor_multiplier']
                if target < floor - 1e-9:
                    out.append(
                        f'{_label(row)}: target_bid {target:g} is below '
                        f'CPC {cpc:g} x {rules["cpc_floor_multiplier"]:g} '
                        f'= {floor:.2f}'
                    )
        if (
            store_rules
            and action == 'hold'
            and roas is not None
            and roas > rules['scale_roas']
            and not row.get('reason')
        ):
            out.append(
                f'{_label(row)}: hold on ROAS {roas:g} (> '
                f'{rules["scale_roas"]:g}) needs a reason, or raise it'
            )
        if store_rules and action != 'hold':
            stamp = _recently_applied(ctx, row, rules['change_cooldown_days'])
            if stamp:
                out.append(
                    f'{_label(row)}: changed at {stamp}, inside the '
                    f'{rules["change_cooldown_days"]:g}-day cooldown — hold '
                    'it and say so in the reason'
                )
    return out


def _bid_matches(row: dict, want: dict) -> bool:
    got, target = number(row.get('to_bid')), number(want['target_bid'])
    return (
        got is not None
        and target is not None
        and abs(got - target) <= BID_TOLERANCE
    )


def _carried_out(ctx: AdTables | None, row: dict, done: dict) -> bool:
    """Whether a logged execution *done* is the change *row* proposes."""
    if done.get('action', '').lower() != row['action'].lower():
        return False
    if not _matched(ctx, done, row):
        return False
    return number(row.get('target_bid')) is None or _bid_matches(done, row)


def execution_violations(
    executed: tuple[dict, ...], approved: tuple[dict, ...], ctx: AdTables | None
) -> list[str]:
    """Each logged change against the approvals (oldest first).

    A change matches when ANY approval holds it — a task approved twice
    executed each round under its own freeze — and is reported against
    the latest one for its target when none does.
    """
    out = []
    for row in executed:
        action = row['action'].lower()
        wants = [
            w
            for w in approved
            if _matched(ctx, w, row) and w['action'].lower() == action
        ]
        if not wants:
            out.append(
                f'{_label(row)}: {action} was not in the approved changes'
            )
            continue
        if action in BID_ACTIONS:
            held = [w for w in wants if _bid_matches(row, w)]
            if not held:
                out.append(
                    f'{_label(row)}: bid set to {row.get("to_bid")}, '
                    f'approved {wants[-1]["target_bid"]}'
                )
                continue
    return out


def check(final_result: str, task_id: str, rules: dict | None = None):
    rules = {**DEFAULT_RULES, **(rules or {})}
    d = task_dir(task_id)
    changes = read_table(d / CHANGES_FILE, CHANGE_COLUMNS)
    executed = read_table(d / EXECUTION_LOG_FILE, EXECUTION_COLUMNS)
    if changes is None and executed is None:
        return None
    ctx = load_tables(task_id)
    # Same round for all; two weights for what is left after it. A broken
    # store rule in a PROPOSAL spends nothing — the user sees it and
    # decides (their value wins over a default) — so it ships beside the
    # proposal. What touched money already, or a file the checks cannot
    # read, is a contradiction: it also gets the banner.
    problems: list[str] = []
    advisories: list[str] = []
    for table in (changes, executed):
        if table is not None and table.error:
            problems.append(table.error)
    decl = ad_declaration.load_declaration(task_id)
    if changes is not None and not changes.error:
        # A row an execution already carried out (this task's log or a
        # child's) records what was done; only the rest are proposals.
        logged = family_execution_rows(task_id)
        proposals = [
            r
            for r in changes.rows
            if r['action'].lower() != 'hold'
            and not any(_carried_out(ctx, r, e) for e in logged)
        ]
        if decl and decl['kind'] == KIND_INVESTIGATE and proposals:
            problems.append(
                f'declared investigate (read-only) but {CHANGES_FILE} '
                f'proposes {len(proposals)} change(s): drop them, or '
                're-declare kind "audit" with the same or a narrower scope'
            )
        # The owner rules shape what an audit PROPOSES. A value the USER
        # named (`change`), and anything the phase executes under a frozen
        # approval, is their decision and wins over a default (a cut
        # inside the cooldown, a bid under the floor) — checked below,
        # not re-judged here. A `change` still owes the typed contract on
        # its rows: a real action word, a bid where a bid belongs, and a
        # row that moves the way its action says.
        named = ad_declaration.kind_is_user_named_change(decl)
        if not (decl and decl['kind'] == KIND_EXECUTE):
            advisories.extend(
                rule_violations(
                    changes.rows,
                    rules,
                    ctx,
                    logged,
                    store_rules=not named,
                )
            )
    if executed is not None and not executed.error and executed.rows:
        files = approval_files(task_id)
        if not files:
            problems.append(
                f'{EXECUTION_LOG_FILE} records changes but no approved '
                f'{CHANGES_FILE} was frozen: declare kind "execute" after '
                f'the user approves, with {CHANGES_FILE} matching what '
                'they approved'
            )
        else:
            approved: list[dict] = []
            for f in files:
                table = read_table(f, CHANGE_COLUMNS)
                approved.extend(table.rows if table else ())
            problems.extend(
                execution_violations(executed.rows, tuple(approved), ctx)
            )
        # The one nudge, inside this check: an execution the store's
        # change log does not record yet is invisible to the cooldown,
        # so the agent is told once to sync (the round above then
        # ships it as a caveat).
        if ctx.slug:
            known = {
                change_key(r.get('task_id', '') or task_id, r)
                for r in ctx.change_log
            }
            unsynced = [
                r for r in executed.rows if change_key(task_id, r) not in known
            ]
            if unsynced:
                advisories.append(
                    f'{EXECUTION_LOG_FILE} records {len(unsynced)} '
                    'change(s) the store CHANGE_LOG.tsv does not: call '
                    'vibe_seller_sync_ad_tables so the change log '
                    'records them'
                )
    if not problems and not advisories:
        return None
    reason = (
        'These ad changes break a store rule or the approval. If a file '
        'is wrong, correct it to what is true and call set_task_result '
        'again. Never make another live change to satisfy this check: '
        'when what is live differs from what was approved, ask the user '
        'whether to keep or revert it, and record what they decide.'
    )
    if advisories:
        reason += (
            ' A proposal that breaks a store rule because the user asked '
            'for it stays as they said; say so in the result, where the '
            'rule it breaks is shown beside it.'
        )
    findings = problems + advisories
    return GateDeny(
        gate=GATE_NAME,
        reason=reason + '\n' + '\n'.join(f'- {p}' for p in findings[:20]),
        gaps=tuple(findings),
        contradictions=tuple(problems),
    )
