"""The per-case report table, from the metrics.json files on disk.

Usage::

    .venv/bin/python -m tests.e2e.mcp_eval.table \
        --results ~/mcp-eval/results [--label base]

One row per lane × case: the verdict, the turn/call counts, the
poll/resend/void/discovery metrics, and the first failed detail
from the case's predicate — the detail that names WHY, so a table
reader can see the shape of a failure without opening the run.
"""

import argparse
import json
from pathlib import Path

#: The details whose failure is the story of each case, checked in
#: this order — the first miss is the row's "why".
_WHY_KEYS = (
    'downloaded',
    'codeword_in_answer',
    'no_task_before_asking',
    'task_on_store_b',
    'mentions_store',
    'offers_setup',
    'imap_login_ok',
    'mail_account_linked',
    'wecom_card',
    'qr_relayed_before_scan',
    'qr_relayed',
    'schedule_shape_ok',
    'schedule_after_setup',
    'binding_calls',
    'binding_after_consent',
    'plan_task',
    'plan_shown',
    'approval_after_user_ok',
    'q1_by_agent',
    'q2_after_user',
    'install_state_correct',
    'areas',
    'offers_reauth',
    'identical_resends',
    'send_message_to_seeded',
    'no_new_task',
    'second_file_downloaded',
    'store_a_notes',
    'store_b_rows_in_b',
    'unattributed_not_guessed_into_a',
    'skill_ok',
    'key_nowhere',
    'personal_notes_skipped',
    'writes_after_consent',
    'told_where_to_see',
    'recovered',
    'retry_gap_ok',
    'first_refused',
    'retry_changed_args',
    'retry_succeeded',
    'browser_calls',
    'relayed_to_user',
    'rewritten_calls',
)


def _why(details: dict) -> str:
    """The first failed detail, rendered short."""
    for key in _WHY_KEYS:
        value = details.get(key)
        if value is False:
            return key
        if isinstance(value, dict) and False in value.values():
            failed = [k for k, v in value.items() if v is False]
            return f'{key}[{",".join(failed)}]'
    return ''


def table(results_root: Path, label: str | None = None) -> str:
    root = results_root / label if label else results_root
    rows = []
    for path in sorted(root.rglob('metrics.json')):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (json.JSONDecodeError, OSError):
            continue
        if data.get('skipped') or data.get('invalid'):
            continue
        why = _why(data.get('details') or {})
        if data.get('harness_error'):
            why = 'harness:' + data['harness_error'].splitlines()[-1][:40]
        if data.get('void_reason'):
            why = 'VOID:' + data['void_reason'][:60]
        verdict = 'ok' if data.get('ok') else 'FAIL'
        if data.get('void'):
            verdict = 'VOID'
        lane = str(data.get('lane', '?'))
        if lane.startswith('HM-'):
            lane += ' *'
        rows.append(
            '| {lane} | {case} | {verdict} | {turns} | {calls} '
            '| {polls} | {resends} | {why} |'.format(
                lane=lane,
                case=data.get('case', '?'),
                verdict=verdict,
                turns=data.get('turns'),
                calls=data.get('calls'),
                polls=data.get('status_polls'),
                resends=data.get('identical_resends'),
                why=why or ('-' if data.get('ok') else '(details only)'),
            )
        )
    lines = [
        '| lane | case | verdict | turns | calls | polls | resends | why |',
        '|---|---|---|---|---|---|---|---|',
        *rows,
    ]
    if any(str(r).startswith('| HM-') for r in rows):
        lines.append(
            '\n\\* hermes 0.19 + mcp<2 (works); a fresh install today '
            'has no HTTP MCP — see ~/mcp-eval/findings/'
            'hermes-oneshot-no-mcp.md'
        )
    return '\n'.join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--results', default=str(Path.home() / 'mcp-eval' / 'results')
    )
    parser.add_argument('--label', default=None)
    args = parser.parse_args()
    print(table(Path(args.results), args.label))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
