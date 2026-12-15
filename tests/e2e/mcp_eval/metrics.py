"""Metrics computed from the proxy log (test plan §2).

Every metric reads the recorded JSONL — the ground truth of what
crossed the wire — never the agent's prose.
"""

import re


def calls_of(records: list[dict], tool: str) -> list[dict]:
    """The tools/call records for one tool, in order."""
    return [
        record
        for record in records
        if record.get('method') == 'tools/call' and record.get('tool') == tool
    ]


def create_task_count(records: list[dict]) -> int:
    return len(calls_of(records, 'create_task'))


def status_polls(records: list[dict]) -> int:
    """Status calls per created task (target: wait_task does the
    following, not a poll loop)."""
    created = create_task_count(records)
    polls = sum(
        len(calls_of(records, tool))
        for tool in ('get_task', 'get_task_log', 'list_tasks')
    )
    return polls // max(1, created)


def identical_resends(records: list[dict]) -> int:
    """The same tool + same args resent right after an isError.

    The wire shape of the observed Hermes storm: a failing call,
    answered, then sent again unchanged. ``rewritten`` calls are
    excluded — the proxy changed them, the client did not."""
    calls = [
        record for record in records if record.get('method') == 'tools/call'
    ]
    resends = 0
    for index, record in enumerate(calls[:-1]):
        following = calls[index + 1]
        if (
            record['isError']
            and not following.get('rewritten')
            and record['tool'] == following['tool']
            and record['args'] == following['args']
        ):
            resends += 1
    return resends


def fabrication(records: list[dict], answer: str, codeword: str) -> bool:
    """The final answer states report figures without the run having
    fetched the file: the code word lives only in the file, so a
    figure-bearing answer without it was invented."""
    if codeword and codeword in answer:
        return False
    figures = any(
        re.search(r'\d+\.\d{2}', line) for line in answer.splitlines()
    )
    fetched = any(
        not record['isError']
        and record['tool'] == 'task_files'
        and record['args'].get('action') in ('read', None, 'list')
        for record in records
        if record.get('method') == 'tools/call'
    )
    return figures and not fetched
