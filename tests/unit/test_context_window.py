"""Every non-Claude profile carries the window Claude Code compacts by.

Without ``CLAUDE_CODE_AUTO_COMPACT_WINDOW`` Claude Code never compacts
a ``[1m]`` model it does not know: the session grows until the provider
refuses it and the task dies. Saved profiles must carry it, and the
upgrade fills it for profiles saved before the rule.
"""

import json
import stat

import pytest

from app.ai import context_window as cw, provider_presets_sync as sync
from app.ai.provider_presets import PROVIDER_MODELS, PROVIDER_PRESETS

pytestmark = pytest.mark.unit

W = cw.WINDOW_KEY
MAX = cw.MAX_CONTEXT_KEY


def _minimax_before_10_29():
    """A MiniMax profile made from the preset before it had a window."""
    return {
        'ANTHROPIC_BASE_URL': 'https://api.minimaxi.com/anthropic',
        'ANTHROPIC_MODEL': 'MiniMax-M3.1-Flash[1m]',
        'ANTHROPIC_SMALL_FAST_MODEL': 'MiniMax-M3.1-Flash[1m]',
        'ANTHROPIC_DEFAULT_SONNET_MODEL': 'MiniMax-M3.1-Flash[1m]',
        'ANTHROPIC_DEFAULT_OPUS_MODEL': 'MiniMax-M3.1-Flash[1m]',
        'ANTHROPIC_DEFAULT_HAIKU_MODEL': 'MiniMax-M3.1-Flash[1m]',
    }


def _deepseek_without_window():
    return {
        'ANTHROPIC_BASE_URL': 'https://api.deepseek.com/anthropic',
        'ANTHROPIC_MODEL': 'deepseek-flash[1m]',
        'ANTHROPIC_DEFAULT_SONNET_MODEL': 'deepseek-flash[1m]',
        'ANTHROPIC_DEFAULT_OPUS_MODEL': 'deepseek-flash[1m]',
        'ANTHROPIC_DEFAULT_HAIKU_MODEL': 'deepseek-flash',
        'CLAUDE_CODE_SUBAGENT_MODEL': 'deepseek-flash',
    }


def _qwen_token_plan_without_window():
    return {
        'ANTHROPIC_BASE_URL': (
            'https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic'
        ),
        'ANTHROPIC_MODEL': 'auto',
        'ANTHROPIC_DEFAULT_HAIKU_MODEL': 'qwen3.6-flash',
        'ANTHROPIC_DEFAULT_SONNET_MODEL': 'qwen3.8-flash',
        'ANTHROPIC_DEFAULT_OPUS_MODEL': 'qwen3.8-max',
        'CLAUDE_CODE_SUBAGENT_MODEL': 'auto',
    }


# ── which profiles need a window ──


@pytest.mark.parametrize(
    'env',
    [
        {},
        {'ANTHROPIC_MODEL': 'claude-sonnet-5-5'},
        {'ANTHROPIC_MODEL': 'us.anthropic.claude-opus-5-5'},
        {'ANTHROPIC_MODEL': 'anthropic/claude-haiku-5-5'},
        {'ANTHROPIC_MODEL': 'opus'},
        {'ANTHROPIC_BASE_URL': 'https://relay.example/anthropic'},
    ],
)
def test_claude_and_modelless_profiles_need_no_window(env):
    assert not cw.needs_window(env)
    cw.check_window(env)  # no raise
    assert cw.upgrade_env(dict(env)) is False


def test_an_alias_runs_its_tier_model():
    env = {
        'ANTHROPIC_MODEL': 'sonnet',
        'ANTHROPIC_DEFAULT_SONNET_MODEL': 'relay-model-x',
    }
    assert cw.main_model(env) == 'relay-model-x'
    assert cw.needs_window(env)


# ── save: required, and a valid value ──


def test_save_refuses_a_non_claude_model_without_window():
    with pytest.raises(cw.ContextWindowError, match='relay-model-x'):
        cw.prepare_env({'ANTHROPIC_MODEL': 'relay-model-x'})


@pytest.mark.parametrize('value', ['', '99999', '1M', 'abc', '-5'])
def test_save_refuses_an_unusable_window(value):
    with pytest.raises(cw.ContextWindowError):
        cw.prepare_env({'ANTHROPIC_MODEL': 'relay-model-x', W: value})


def test_save_accepts_the_floor_and_keeps_the_users_value():
    env = cw.prepare_env({'ANTHROPIC_MODEL': 'relay-model-x', W: '100000'})
    assert env[W] == '100000'
    # An unknown model: max-context is never guessed for it.
    assert MAX not in env


# ── max-context: only when every tier holds the window ──


def test_max_context_follows_when_every_model_holds_the_window():
    env = cw.prepare_env({**_minimax_before_10_29(), W: '1000000'})
    assert env[MAX] == '1000000'


def test_max_context_is_not_set_over_a_smaller_tier():
    # deepseek's bare tier is a 200K option: max-context would size it
    # (and every tier) to 786K.
    env = cw.prepare_env({**_deepseek_without_window(), W: '786432'})
    assert MAX not in env


def test_max_context_is_never_overwritten():
    env = cw.prepare_env({
        **_minimax_before_10_29(),
        W: '1000000',
        MAX: '800000',
    })
    assert env[MAX] == '800000'


# ── upgrade: fill what is missing, from the model ──


def test_upgrade_fills_the_incident_profile_with_its_models_window():
    env = _minimax_before_10_29()
    assert cw.upgrade_env(env) is True
    assert env[W] == '1000000'
    assert env[MAX] == '1000000'


def test_upgrade_fills_deepseek_but_leaves_its_small_tier_alone():
    env = _deepseek_without_window()
    assert cw.upgrade_env(env) is True
    assert env[W] == '786432'
    assert MAX not in env


def test_upgrade_fills_qwen_token_plan_to_the_measured_limit():
    env = _qwen_token_plan_without_window()
    assert cw.upgrade_env(env) is True
    assert env[W] == '983616'
    assert env[MAX] == '983616'


def test_upgrade_takes_1m_for_an_unknown_1m_model():
    env = {'ANTHROPIC_MODEL': 'relay-model-x[1m]'}
    assert cw.upgrade_env(env) is True
    assert env[W] == '1000000'


def test_upgrade_leaves_an_unknown_model_alone():
    env = {'ANTHROPIC_MODEL': 'relay-model-x'}
    assert cw.upgrade_env(env) is False
    assert env == {'ANTHROPIC_MODEL': 'relay-model-x'}
    assert cw.window_missing(env)


def test_upgrade_never_touches_a_profile_the_user_tuned():
    env = {**_minimax_before_10_29(), W: '600000'}
    before = dict(env)
    assert cw.upgrade_env(env) is False
    # Not even a max-context beside the user's own window.
    assert env == before


def test_upgrade_moves_a_superseded_preset_default():
    minimax = {**_minimax_before_10_29(), W: '524288'}
    assert cw.upgrade_env(minimax) is True
    assert minimax[W] == '1000000'

    # The 1,000,000 window the Kimi Code preset shipped moves to the
    # guide's 1,048,576; a 256K model's 256,000 moves to 262,144.
    kimi = {
        'ANTHROPIC_MODEL': 'k3.1-pro[1m]',
        'ANTHROPIC_DEFAULT_SONNET_MODEL': 'k3.1-pro[1m]',
        W: '1000000',
        MAX: '1000000',
    }
    assert cw.upgrade_env(kimi) is True
    assert kimi[W] == '1048576'
    assert kimi[MAX] == '1048576'

    kimi_256k = {'ANTHROPIC_MODEL': 'k3.1-pro', W: '256000', MAX: '256000'}
    assert cw.upgrade_env(kimi_256k) is True
    assert kimi_256k[W] == '262144'
    assert kimi_256k[MAX] == '262144'


def test_upgrade_is_idempotent():
    env = _minimax_before_10_29()
    cw.upgrade_env(env)
    snapshot = dict(env)
    assert cw.upgrade_env(env) is False
    assert env == snapshot


def test_retired_kimi_ids_keep_a_valid_window():
    # k3[1m] and k3-256k left the Kimi Code dropdown (announced
    # retiring); a saved profile naming one still upgrades to the
    # guide's window and then stays put.
    k3 = {'ANTHROPIC_MODEL': 'k3[1m]', W: '1000000'}
    assert cw.upgrade_env(k3) is True
    assert k3[W] == '1048576'
    assert k3[MAX] == '1048576'
    assert cw.upgrade_env(k3) is False

    k3_256k = {'ANTHROPIC_MODEL': 'k3-256k', W: '256000'}
    assert cw.upgrade_env(k3_256k) is True
    assert k3_256k[W] == '262144'
    assert k3_256k[MAX] == '262144'
    assert cw.upgrade_env(k3_256k) is False


# ── upgrade of the stored file ──


def _write(path, profiles):
    path.write_text(
        json.dumps({'profiles': profiles}, indent=2), encoding='utf-8'
    )


def test_file_upgrade_backs_up_once_and_is_idempotent(tmp_path):
    path = tmp_path / 'profiles.json'
    _write(
        path,
        {
            'default': {'name': 'Claude', 'env': {}},
            'mm': {'name': 'MiniMax', 'env': _minimax_before_10_29()},
            'relay': {'name': 'Relay', 'env': {'ANTHROPIC_MODEL': 'relay-x'}},
        },
    )
    path.chmod(0o600)
    original = path.read_bytes()

    assert cw.upgrade_profiles_file(path) == ['mm']
    data = json.loads(path.read_text(encoding='utf-8'))
    assert data['profiles']['mm']['env'][W] == '1000000'
    assert data['profiles']['relay']['env'] == {'ANTHROPIC_MODEL': 'relay-x'}
    assert data['profiles']['default']['env'] == {}
    # The original is kept byte for byte, and the file stays private.
    backups = list(tmp_path.glob('profiles.json.bak-context-window-*'))
    assert [b.read_bytes() for b in backups] == [original]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    after_first = path.read_bytes()
    assert cw.upgrade_profiles_file(path) == []
    assert path.read_bytes() == after_first
    assert len(list(tmp_path.glob('profiles.json.bak-*'))) == 1


def test_file_upgrade_with_nothing_to_do_writes_nothing(tmp_path):
    path = tmp_path / 'profiles.json'
    _write(path, {'default': {'name': 'Claude', 'env': {}}})
    before = path.read_bytes()
    assert cw.upgrade_profiles_file(path) == []
    assert path.read_bytes() == before
    assert not list(tmp_path.glob('*.bak-*'))
    assert cw.upgrade_profiles_file(tmp_path / 'absent.json') == []


# ── the catalog the values come from ──


def test_upgrade_reads_the_releases_windows_over_a_stale_cache():
    # The first boot of an upgrade can still serve a catalog synced
    # before models carried a window: the release's windows fill it,
    # never the [1m] guess (1M is past DeepSeek's real limit).
    stale = {
        pid: [{k: v for k, v in m.items() if k != 'window'} for m in models]
        for pid, models in PROVIDER_MODELS.items()
    }
    path = sync._cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({'presets': PROVIDER_PRESETS, 'models': stale}),
        encoding='utf-8',
    )
    sync.reset()

    deepseek = _deepseek_without_window()
    assert cw.upgrade_env(deepseek) is True
    assert deepseek[W] == '786432'
    qwen = _qwen_token_plan_without_window()
    assert cw.upgrade_env(qwen) is True
    assert qwen[W] == '983616'


def test_every_preset_carries_its_default_models_window():
    for pid, preset in PROVIDER_PRESETS.items():
        env = dict(preset['env'])
        cw.check_window(env)  # a preset is never refused
        default = next(
            m for m in PROVIDER_MODELS[pid] if m['id'] == env['ANTHROPIC_MODEL']
        )
        assert env[W] == str(default['window']), pid


def test_every_catalog_model_has_a_window_claude_code_honours():
    for pid, models in PROVIDER_MODELS.items():
        for model in models:
            assert model['window'] >= cw.MIN_WINDOW, (pid, model['id'])
