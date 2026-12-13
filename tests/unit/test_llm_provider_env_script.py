"""``scripts/llm_provider_env.sh`` — resolve a provider variable,
carry its named providers' secrets.

The script is the bridge between GitHub's provider VARIABLES
(``E2E_PROVIDER_MAP`` / ``E2E_SMOKE_PROVIDER`` / ``AI_TEST_PROVIDERS``)
and the provider SECRETS: ``resolve`` turns a comma-separated value
into the padded JSON array the workflows index inside
``secrets[format(...)]`` lookups, ``export`` turns the
``LLM_SLOT<i>_<FIELD>`` secret values back into the ``{NAME}_*``
env vars the tests read. These tests pin both directions, including
every failure mode that must be loud (empty variable, malformed
name, more distinct providers than slots).
"""

import json
import os
from pathlib import Path
import re
import subprocess

import pytest

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'llm_provider_env.sh'


def _run(
    args: list[str], env: dict | None = None
) -> subprocess.CompletedProcess:
    full = dict(os.environ)
    full.pop('GITHUB_ENV', None)
    if env:
        full.update(env)
    return subprocess.run(
        ['bash', str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding='utf-8',
        env=full,
    )


def _slot_count() -> int:
    text = SCRIPT.read_text(encoding='utf-8')
    return int(re.search(r'^SLOT_COUNT=(\d+)$', text, re.MULTILINE).group(1))


class TestResolve:
    def test_dedupes_and_uppercases_in_first_appearance_order(self):
        r = _run([
            'resolve',
            'E2E_PROVIDER_MAP',
            'alpha,beta,gamma_two,alpha,beta,gamma_two,beta,gamma_two',
        ])
        assert r.returncode == 0, r.stderr
        slots = ['ALPHA', 'BETA', 'GAMMA_TWO']
        pads = [''] * (_slot_count() - len(slots))
        assert json.loads(r.stdout) == slots + pads

    def test_empty_value_fails_loudly_naming_the_variable(self):
        r = _run(['resolve', 'E2E_SMOKE_PROVIDER', '   '])
        assert r.returncode == 1
        assert (
            '::error::repo variable E2E_SMOKE_PROVIDER is not set' in r.stderr
        )

    def test_more_distinct_providers_than_slots_fails_loudly(self):
        r = _run([
            'resolve',
            'AI_TEST_PROVIDERS',
            ','.join(f'p{i}' for i in range(7)),
        ])
        assert r.returncode == 1
        assert '::error::' in r.stderr
        assert '7 distinct providers' in r.stderr

    def test_malformed_name_fails_loudly(self):
        r = _run(['resolve', 'E2E_PROVIDER_MAP', 'Bad_Name'])
        assert r.returncode == 1
        assert '::error::' in r.stderr

    def test_padding_always_fills_to_the_slot_count(self):
        r = _run(['resolve', 'AI_TEST_PROVIDERS', 'alpha'])
        assert r.returncode == 0, r.stderr
        arr = json.loads(r.stdout)
        assert len(arr) == _slot_count()
        assert arr[0] == 'ALPHA'
        assert all(name == '' for name in arr[1:])


class TestExport:
    def test_writes_provider_named_env_to_github_env(self, tmp_path):
        target = tmp_path / 'env'
        r = _run(
            ['export', 'alpha,beta,gamma_two'],
            env={
                'GITHUB_ENV': str(target),
                'LLM_SLOT0_API_KEY': 'sk-a',
                'LLM_SLOT0_MODEL': 'm-a',
                'LLM_SLOT1_API_KEY': 'sk-b',
                'LLM_SLOT1_BASE_URL': 'https://endpoint.example',
                'LLM_SLOT2_API_KEY': 'sk-g',
            },
        )
        assert r.returncode == 0, r.stderr
        text = target.read_text(encoding='utf-8')
        # Underscored preset ids map to the secret naming the tests
        # read (gamma_two -> GAMMA_TWO_*).
        assert 'ALPHA_API_KEY<<LLM_EOF\nsk-a\nLLM_EOF\n' in text
        assert 'ALPHA_MODEL<<LLM_EOF\nm-a\nLLM_EOF\n' in text
        assert 'BETA_API_KEY<<LLM_EOF\nsk-b\nLLM_EOF\n' in text
        assert 'BETA_BASE_URL<<LLM_EOF\nhttps://endpoint.example\n' in text
        assert 'GAMMA_TWO_API_KEY<<LLM_EOF\nsk-g\nLLM_EOF\n' in text
        # Unset fields stay absent, never written empty.
        assert 'ALPHA_BASE_URL' not in text
        assert 'GAMMA_TWO_MODEL' not in text

    def test_missing_api_key_warns_and_writes_nothing_for_it(self, tmp_path):
        target = tmp_path / 'env'
        r = _run(
            ['export', 'beta'],
            env={
                'GITHUB_ENV': str(target),
                'LLM_SLOT0_BASE_URL': 'https://endpoint.example',
            },
        )
        assert r.returncode == 0, r.stderr
        assert '::warning::BETA_API_KEY is not set' in r.stderr
        assert 'BETA_API_KEY' not in target.read_text(encoding='utf-8')

    def test_without_github_env_prints_plain_assignments(self):
        r = _run(
            ['export', 'alpha'],
            env={'LLM_SLOT0_API_KEY': 'sk-a'},
        )
        assert r.returncode == 0, r.stderr
        assert r.stdout == 'ALPHA_API_KEY=sk-a\n'
