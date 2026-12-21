"""Workflow tests for AI profile CRUD and presets."""

import pytest

from app.ai.model_sources import ModelSourceError
from app.ai.profile_validation import ProfileValidationResult
from app.ai.profiles import ProfileManager
from tests.workflow.conftest import wait_for_task

pytestmark = pytest.mark.workflow


class TestProfileCrud:
    async def test_create_profile_roundtrip(self, admin_client):
        r = await admin_client.post(
            '/api/profiles',
            json={
                'id': 'test-profile',
                'name': 'Test',
                'env': {'FOO': 'bar'},
                'description': 'A test profile',
            },
        )
        assert r.status_code == 200
        created = r.json()
        assert created['id'] == 'test-profile'
        assert created['env'] == {'FOO': 'bar'}

        # List and verify present
        r = await admin_client.get('/api/profiles')
        assert r.status_code == 200
        ids = [p['id'] for p in r.json()['profiles']]
        assert 'test-profile' in ids

    async def test_create_with_preset_env(self, admin_client):
        # Get presets
        r = await admin_client.get('/api/profiles/presets')
        presets = r.json()['presets']
        assert 'kimi' in presets

        # Create profile using preset env vars
        kimi_env = presets['kimi']['env']
        r = await admin_client.post(
            '/api/profiles',
            json={
                'id': 'my-kimi',
                'name': 'My Kimi',
                'env': {**kimi_env, 'ANTHROPIC_API_KEY': 'sk-xxx'},
            },
        )
        assert r.status_code == 200
        assert r.json()['env']['ANTHROPIC_MODEL'] == 'k3.1-pro[1m]'

    async def test_update_profile_env_vars(self, admin_client):
        # Create
        await admin_client.post(
            '/api/profiles',
            json={
                'id': 'upd-profile',
                'name': 'Update Me',
                'env': {'A': '1'},
            },
        )
        # Update
        r = await admin_client.put(
            '/api/profiles/upd-profile',
            json={'env': {'A': '2', 'B': '3'}},
        )
        assert r.status_code == 200
        assert r.json()['env'] == {'A': '2', 'B': '3'}

    async def test_delete_custom_profile(self, admin_client):
        await admin_client.post(
            '/api/profiles',
            json={
                'id': 'del-me',
                'name': 'Delete Me',
                'env': {},
            },
        )
        r = await admin_client.delete('/api/profiles/del-me')
        assert r.status_code == 200

        # Verify gone
        r = await admin_client.get('/api/profiles')
        ids = [p['id'] for p in r.json()['profiles']]
        assert 'del-me' not in ids

    async def test_cannot_delete_default(self, admin_client):
        r = await admin_client.delete('/api/profiles/default')
        assert r.status_code == 400

    async def test_presets_returns_known_providers(self, admin_client):
        r = await admin_client.get('/api/profiles/presets')
        assert r.status_code == 200
        presets = r.json()['presets']
        for name in (
            'kimi',
            'kimi_paygo',
            'kimi_paygo_intl',
            'minimax',
            'minimax_intl',
            'glm',
            'glm_intl',
            'deepseek',
            'qwen',
            'qwen_intl',
            'qwen_coding',
            'qwen_coding_intl',
            'qwen_token',
            'qwen_token_intl',
            'mimo',
            'mimo_token',
            'mimo_token_sgp',
            'mimo_token_ams',
        ):
            assert name in presets
            assert 'name' in presets[name]
            assert 'env' in presets[name]

    async def test_grouped_presets_expose_group_and_variant(self, admin_client):
        """Every provider whose region / payment path needs a different
        host is a group whose variants carry their own label, so the UI
        renders one top-level entry and the user just picks a variant —
        nobody hand-edits ANTHROPIC_BASE_URL."""
        r = await admin_client.get('/api/profiles/presets')
        presets = r.json()['presets']

        def group(name):
            return {pid for pid, p in presets.items() if p.get('group') == name}

        expected = {
            'Kimi': {'kimi', 'kimi_paygo', 'kimi_paygo_intl'},
            'MiniMax': {'minimax', 'minimax_intl'},
            'GLM': {'glm', 'glm_intl'},
            'Alibaba Cloud': {
                'qwen',
                'qwen_intl',
                'qwen_coding',
                'qwen_coding_intl',
                'qwen_token',
                'qwen_token_intl',
            },
            'MiMo': {'mimo', 'mimo_token', 'mimo_token_sgp', 'mimo_token_ams'},
        }
        for name, ids in expected.items():
            assert group(name) == ids, name
            labels = [presets[pid]['variant'] for pid in ids]
            assert all(labels), f'{name}: variant missing'
            assert len(set(labels)) == len(labels), f'{name}: dup variant'
        # The existing ids stay the FIRST variant of their group, so a
        # click on the group lands where it always did.
        firsts = {}
        for pid, p in presets.items():
            firsts.setdefault(p.get('group'), pid)
        assert firsts['Kimi'] == 'kimi'
        assert firsts['MiniMax'] == 'minimax'
        # Standalone providers stay ungrouped.
        assert not presets['deepseek'].get('group')

    async def test_preset_base_urls_are_unique_and_concrete(self, admin_client):
        """profile_kind() maps a profile back to its preset by base URL,
        so two presets may never share one; and no preset may ship a
        ``{placeholder}`` host the user has to edit by hand."""
        r = await admin_client.get('/api/profiles/presets')
        presets = r.json()['presets']
        urls = [p['env']['ANTHROPIC_BASE_URL'] for p in presets.values()]
        assert len(urls) == len(set(urls))
        for pid, url in zip(presets, urls, strict=True):
            assert '{' not in url, f'{pid} base URL needs hand-editing'

    async def test_presets_expose_model_options(self, admin_client):
        """Every preset ships a non-empty model dropdown that offers the
        env's ANTHROPIC_MODEL — the UI and the injected env must agree
        on the default model (the list is ordered newest first, so the
        default need not lead it)."""
        r = await admin_client.get('/api/profiles/presets')
        presets = r.json()['presets']
        for pid, preset in presets.items():
            models = preset.get('models')
            assert models, f'{pid} has no model options'
            for opt in models:
                assert opt['id'] and opt['label']
            ids = [opt['id'] for opt in models]
            assert preset['env']['ANTHROPIC_MODEL'] in ids, (
                f'{pid}: ANTHROPIC_MODEL must be one of the model options'
            )

    async def test_vision_labels_match_live_probe(self, admin_client):
        """Vision flags are pinned to what a live 2-color image probe
        (64x64 red + blue, x3) actually found — NOT web search:

        - Qwen plus / flash / VL read both colors -> vision
          (live-verified on the pay-go endpoint, 2026-10).
        - qwen3.7-max (400 on images) and glm-5.3 (misnamed both
          colors) -> text-only.
        - 2026-10-29 re-probe: glm-5.3-flash (Z.AI), deepseek-flash,
          MiniMax-M3.1-Flash and MiniMax-M3 (api.minimax.cn) all named
          red+blue correctly x3 -> vision. This settles the old
          MiniMax-M3 doc-vs-live conflict in favor of the doc (the
          earlier contradicting probe predates the M3 rollout).
        - Kimi has no usable key (lapsed Kimi Code subscription), so
          its vision is doc-verified (Moonshot's vision guide lists
          kimi-k3.1-pro / kimi-k3 / kimi-k2.7-code) -> True.
        - MiMo has no key here either, so its vision is doc-verified
          (MiMo's image-understanding guide lists all three v2.6 chat
          models as supporting image input) -> True.
        - qwen3.8-max / qwen3.8-flash live-probed 2026-11-10 on the
          pay-go endpoint (red+blue, 3x each) -> True on every Qwen
          plan that lists them.
        - Token Plan ``auto`` live-probed 2026-11-10 on China -> True;
          the international plan is the same router -> True as well.
        """
        r = await admin_client.get('/api/profiles/presets')
        presets = r.json()['presets']

        def vis(pid, mid):
            m = next(o for o in presets[pid]['models'] if o['id'] == mid)
            return m.get('vision')

        # Live-verified vision-capable
        assert vis('qwen', 'qwen3.7-plus') is True
        assert vis('qwen', 'qwen3.6-flash') is True
        assert vis('deepseek', 'deepseek-flash[1m]') is True
        assert vis('deepseek', 'deepseek-flash') is True
        assert vis('minimax', 'MiniMax-M3.1-Flash[1m]') is True
        assert vis('minimax', 'MiniMax-M3[1m]') is True
        assert vis('glm', 'glm-5.3-flash[1m]') is True
        # Live-verified text-only
        assert vis('qwen', 'qwen3.7-max') is False
        assert vis('deepseek', 'deepseek-v4-pro[1m]') is False
        assert vis('glm', 'glm-5.3[1m]') is False
        assert vis('glm', 'glm-5.2[1m]') is False
        assert vis('glm', 'glm-4.7') is False
        # Kimi: doc-verified vision (Moonshot vision guide), no key.
        assert vis('kimi', 'k3.1-pro[1m]') is True
        assert vis('kimi', 'kimi-for-coding') is True
        # MiniMax-M4: live-verified 2026-12-21 (red+blue x3, 6/6).
        assert vis('minimax', 'MiniMax-M4[1m]') is True
        assert vis('minimax_intl', 'MiniMax-M4[1m]') is True
        # GLM-5.4: live-verified text-only on Z.AI 2026-12-21.
        assert vis('glm', 'glm-5.4[1m]') is False
        assert vis('glm_intl', 'glm-5.4[1m]') is False
        # MiMo: doc-verified vision (MiMo image-understanding guide), no
        # key to live-probe.
        assert vis('mimo', 'mimo-v2.6-pro[1m]') is True
        assert vis('mimo', 'mimo-v2.6-flash[1m]') is True
        assert vis('mimo', 'mimo-v2.6-pro-ultraspeed[1m]') is True
        # qwen3.8: live-verified vision, on every plan that lists it.
        for pid in ('qwen', 'qwen_intl', 'qwen_token', 'qwen_token_intl'):
            assert vis(pid, 'qwen3.8-max') is True, pid
            assert vis(pid, 'qwen3.8-flash') is True, pid
        # Token Plan router: live-verified on China; same router intl.
        assert vis('qwen_token', 'auto') is True
        assert vis('qwen_token_intl', 'auto') is True
        # qwen4-max: live-verified vision 6/6 on the China Token Plan
        # endpoint 2026-12-21 — one flag on every plan listing it.
        for pid in ('qwen', 'qwen_intl', 'qwen_token', 'qwen_token_intl'):
            assert vis(pid, 'qwen4-max') is True, pid

    async def test_presets_match_vendor_docs(self, admin_client):
        """Pin the load-bearing values for the vendor-doc-aligned
        presets so a typo or accidental revert is caught by CI rather
        than only surfacing on a real agent run. Asserts:

        - Kimi: api.kimi.ai endpoint + k3.1-pro[1m] in every slot
          (incl. the FABLE tier) with Kimi's documented 1,048,576
          window on both window vars, and no ENABLE_TOOL_SEARCH (the
          guide's cleanup script deletes it).
        - MiniMax: api.minimax.cn endpoint + M3.1-Flash everywhere (the
          cheap default; M4 is one pick away) and the full 1M
          auto-compact window + effort=max.
        - DeepSeek: deepseek-flash[1m] main/sonnet/opus (the doc's
          current recommendation; flash reads images, v4-pro does
          not), bare deepseek-flash for haiku/subagent, and the 768K
          auto-compact window.
        - GLM: the cheap glm-5.3-flash[1m] default (human-approved;
          5.3[1m] and 5.4[1m] are in the dropdown), 1M window.
        - Qwen split: pay-as-you-go vs Coding Plan vs Token Plan have
          DIFFERENT base URLs and DIFFERENT model name tiers.
        - MiMo: the pay-as-you-go API and the Token Plan are DIFFERENT
          hosts, and every tier is the 1M-context ``mimo-v2.6-pro[1m]``
          with no subagent override, as MiMo's doc sets it — plus the
          auto-compact window, without which Claude Code never compacts
          a ``[1m]`` model it does not know.
        """
        r = await admin_client.get('/api/profiles/presets')
        presets = r.json()['presets']

        kimi = presets['kimi']['env']
        assert kimi['ANTHROPIC_BASE_URL'] == 'https://api.kimi.ai/coding/'
        assert kimi['ANTHROPIC_MODEL'] == 'k3.1-pro[1m]'
        assert kimi['ANTHROPIC_DEFAULT_FABLE_MODEL'] == 'k3.1-pro[1m]'
        assert kimi['ANTHROPIC_DEFAULT_HAIKU_MODEL'] == 'k3.1-pro[1m]'
        assert kimi['CLAUDE_CODE_SUBAGENT_MODEL'] == 'k3.1-pro[1m]'
        assert kimi['CLAUDE_CODE_EFFORT_LEVEL'] == 'high'
        assert kimi['CLAUDE_CODE_AUTO_COMPACT_WINDOW'] == '1048576'
        assert kimi['CLAUDE_CODE_MAX_CONTEXT_TOKENS'] == '1048576'
        assert 'ENABLE_TOOL_SEARCH' not in kimi
        # The Kimi Code dropdown drops the retiring k3 ids (the pay-go
        # platform still offers kimi-k3[1m]), and the highspeed alias
        # carries its documented label.
        kimi_ids = [m['id'] for m in presets['kimi']['models']]
        assert 'k3[1m]' not in kimi_ids
        assert 'k3-256k' not in kimi_ids
        highspeed = next(
            m
            for m in presets['kimi']['models']
            if m['id'] == 'kimi-for-coding-highspeed'
        )
        assert highspeed['label'] == 'K2.7 Code Highspeed'
        assert highspeed['i18n']['zh']['label'] == 'K2.7 Code Highspeed'
        for pid in ('kimi_paygo', 'kimi_paygo_intl'):
            assert 'kimi-k3[1m]' in [m['id'] for m in presets[pid]['models']], (
                pid
            )

        # Kimi open platform (pay-as-you-go): moonshot hosts per region,
        # kimi-k3[1m] in every slot — HAIKU too, because the guide's
        # kimi-k2.7-code is thinking-only.
        for pid, host in (
            ('kimi_paygo', 'https://api.moonshot.cn/anthropic'),
            ('kimi_paygo_intl', 'https://api.moonshot.ai/anthropic'),
        ):
            env = presets[pid]['env']
            assert env['ANTHROPIC_BASE_URL'] == host
            for key in (
                'ANTHROPIC_MODEL',
                'ANTHROPIC_DEFAULT_FABLE_MODEL',
                'ANTHROPIC_DEFAULT_OPUS_MODEL',
                'ANTHROPIC_DEFAULT_SONNET_MODEL',
                'ANTHROPIC_DEFAULT_HAIKU_MODEL',
                'CLAUDE_CODE_SUBAGENT_MODEL',
            ):
                assert env[key] == 'kimi-k3[1m]', (pid, key)
            assert env['CLAUDE_CODE_AUTO_COMPACT_WINDOW'] == '1000000'
            assert env['CLAUDE_CODE_EFFORT_LEVEL'] == 'max'

        mm = presets['minimax']['env']
        assert mm['ANTHROPIC_BASE_URL'] == 'https://api.minimax.cn/anthropic'
        assert mm['ANTHROPIC_MODEL'] == 'MiniMax-M3.1-Flash[1m]'
        assert mm['ANTHROPIC_DEFAULT_HAIKU_MODEL'] == ('MiniMax-M3.1-Flash[1m]')
        assert mm['CLAUDE_CODE_AUTO_COMPACT_WINDOW'] == '1000000'
        assert mm['CLAUDE_CODE_EFFORT_LEVEL'] == 'max'
        # International: same config, international host.
        mm_intl = presets['minimax_intl']['env']
        assert mm_intl['ANTHROPIC_BASE_URL'] == (
            'https://api.minimax.io/anthropic'
        )
        assert {
            k: v for k, v in mm_intl.items() if k != 'ANTHROPIC_BASE_URL'
        } == {k: v for k, v in mm.items() if k != 'ANTHROPIC_BASE_URL'}
        # MiniMax-M4 sits right after the M3.1-Flash default.
        for pid in ('minimax', 'minimax_intl'):
            ids = [m['id'] for m in presets[pid]['models']]
            assert ids[:2] == [
                'MiniMax-M3.1-Flash[1m]',
                'MiniMax-M4[1m]',
            ], (pid, ids)

        glm = presets['glm']['env']
        assert glm['ANTHROPIC_MODEL'] == 'glm-5.3-flash[1m]'
        assert glm['ANTHROPIC_DEFAULT_SONNET_MODEL'] == 'glm-5.3[1m]'
        assert glm['ANTHROPIC_DEFAULT_HAIKU_MODEL'] == 'glm-5.3-flash[1m]'
        glm_intl = presets['glm_intl']['env']
        assert glm_intl['ANTHROPIC_BASE_URL'] == (
            'https://api.z.ai/api/anthropic'
        )
        assert glm_intl['ANTHROPIC_MODEL'] == 'glm-5.3-flash[1m]'
        assert glm_intl['ANTHROPIC_DEFAULT_HAIKU_MODEL'] == (
            'glm-5.3-flash[1m]'
        )
        # GLM-5.4 is in both dropdowns right after GLM-5.3, not default.
        for pid in ('glm', 'glm_intl'):
            ids = [m['id'] for m in presets[pid]['models']]
            assert ids[:3] == [
                'glm-5.3-flash[1m]',
                'glm-5.3[1m]',
                'glm-5.4[1m]',
            ], (pid, ids)

        ds = presets['deepseek']['env']
        assert ds['ANTHROPIC_BASE_URL'] == (
            'https://api.deepseek.com/anthropic'
        )
        assert ds['ANTHROPIC_MODEL'] == 'deepseek-flash[1m]'
        assert ds['ANTHROPIC_DEFAULT_OPUS_MODEL'] == 'deepseek-flash[1m]'
        assert ds['ANTHROPIC_DEFAULT_SONNET_MODEL'] == 'deepseek-flash[1m]'
        assert ds['ANTHROPIC_DEFAULT_HAIKU_MODEL'] == 'deepseek-flash'
        assert ds['CLAUDE_CODE_SUBAGENT_MODEL'] == 'deepseek-flash'
        assert ds['CLAUDE_CODE_EFFORT_LEVEL'] == 'max'
        assert ds['CLAUDE_CODE_AUTO_COMPACT_WINDOW'] == '786432'
        # The legacy var is gone from every preset (no provider doc
        # still sets it).
        for preset in presets.values():
            assert 'ANTHROPIC_SMALL_FAST_MODEL' not in preset['env']

        qwen = presets['qwen']['env']
        assert qwen['ANTHROPIC_BASE_URL'] == (
            'https://dashscope.aliyuncs.com/apps/anthropic'
        )
        assert qwen['ANTHROPIC_MODEL'] == 'qwen3.7-max'
        assert qwen['ANTHROPIC_DEFAULT_HAIKU_MODEL'] == 'qwen3.6-flash'
        # qwen4-max is appended last; the qwen3.7-max default stays.
        for pid in ('qwen', 'qwen_intl'):
            ids = [m['id'] for m in presets[pid]['models']]
            assert ids[-1] == 'qwen4-max', (pid, ids)
        # Qwen gets its window from the token count, not a [1m] suffix
        # (that 400s on DashScope — live-verified). No Qwen id may carry
        # the suffix. 983,616 is the input limit the API reports.
        assert qwen['CLAUDE_CODE_MAX_CONTEXT_TOKENS'] == '983616'
        assert qwen['CLAUDE_CODE_AUTO_COMPACT_WINDOW'] == '983616'
        assert not any('[1m]' in v for v in qwen.values()), (
            'Qwen ids must not use the [1m] suffix'
        )

        qwen_cp = presets['qwen_coding']['env']
        assert qwen_cp['ANTHROPIC_BASE_URL'] == (
            'https://coding.dashscope.aliyuncs.com/apps/anthropic'
        )
        # Coding Plan uses one model uniformly across tiers + subagent
        assert qwen_cp['ANTHROPIC_MODEL'] == 'qwen3.7-plus'
        assert qwen_cp['ANTHROPIC_DEFAULT_OPUS_MODEL'] == 'qwen3.7-plus'
        assert qwen_cp['ANTHROPIC_DEFAULT_SONNET_MODEL'] == 'qwen3.7-plus'
        assert qwen_cp['ANTHROPIC_DEFAULT_HAIKU_MODEL'] == 'qwen3.7-plus'
        assert qwen_cp['CLAUDE_CODE_SUBAGENT_MODEL'] == 'qwen3.7-plus'

        # Token Plan: distinct base URL + Alibaba's current tier
        # routing (auto main/subagent, qwen4-max opus, qwen3.8 sonnet)
        # + the explicit 983,616-token window per Alibaba docs.
        qwen_tp = presets['qwen_token']['env']
        assert qwen_tp['ANTHROPIC_BASE_URL'] == (
            'https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic'
        )
        assert qwen_tp['ANTHROPIC_MODEL'] == 'auto'
        assert qwen_tp['ANTHROPIC_DEFAULT_HAIKU_MODEL'] == 'qwen3.6-flash'
        assert qwen_tp['ANTHROPIC_DEFAULT_SONNET_MODEL'] == 'qwen3.8-flash'
        assert qwen_tp['ANTHROPIC_DEFAULT_OPUS_MODEL'] == 'qwen4-max'
        assert qwen_tp['CLAUDE_CODE_SUBAGENT_MODEL'] == 'auto'
        assert qwen_tp['CLAUDE_CODE_MAX_CONTEXT_TOKENS'] == '983616'
        assert qwen_tp['CLAUDE_CODE_AUTO_COMPACT_WINDOW'] == '983616'

        # International (Singapore): pay-go on the shared intl host (no
        # {WorkspaceId} to hand-edit), and both plans on their own intl
        # hosts with the same model blocks as China.
        qwen_intl = presets['qwen_intl']['env']
        assert qwen_intl['ANTHROPIC_BASE_URL'] == (
            'https://dashscope-intl.aliyuncs.com/apps/anthropic'
        )
        assert qwen_intl['ANTHROPIC_MODEL'] == 'qwen3.7-max'
        qwen_cp_intl = presets['qwen_coding_intl']['env']
        assert qwen_cp_intl['ANTHROPIC_BASE_URL'] == (
            'https://coding-intl.dashscope.aliyuncs.com/apps/anthropic'
        )
        qwen_tp_intl = presets['qwen_token_intl']['env']
        assert qwen_tp_intl['ANTHROPIC_BASE_URL'] == (
            'https://token-plan.ap-southeast-1.maas.aliyuncs.com/apps/anthropic'
        )
        for china, intl in ((qwen_cp, qwen_cp_intl), (qwen_tp, qwen_tp_intl)):
            assert {
                k: v for k, v in intl.items() if k != 'ANTHROPIC_BASE_URL'
            } == {k: v for k, v in china.items() if k != 'ANTHROPIC_BASE_URL'}

        # The six Alibaba variants MUST all diverge on base URL.
        bases = {
            qwen['ANTHROPIC_BASE_URL'],
            qwen_cp['ANTHROPIC_BASE_URL'],
            qwen_tp['ANTHROPIC_BASE_URL'],
            qwen_intl['ANTHROPIC_BASE_URL'],
            qwen_cp_intl['ANTHROPIC_BASE_URL'],
            qwen_tp_intl['ANTHROPIC_BASE_URL'],
        }
        assert len(bases) == 6

        # MiMo: two products on two hosts; the flagship in every tier,
        # carrying the vendor-documented [1m] 1M tag.
        mimo = presets['mimo']['env']
        assert mimo['ANTHROPIC_BASE_URL'] == (
            'https://api.xiaomimimo.com/anthropic'
        )
        assert mimo['ANTHROPIC_MODEL'] == 'mimo-v2.6-pro[1m]'
        assert mimo['ANTHROPIC_DEFAULT_OPUS_MODEL'] == 'mimo-v2.6-pro[1m]'
        assert mimo['ANTHROPIC_DEFAULT_SONNET_MODEL'] == 'mimo-v2.6-pro[1m]'
        assert mimo['ANTHROPIC_DEFAULT_HAIKU_MODEL'] == 'mimo-v2.6-pro[1m]'
        assert 'CLAUDE_CODE_SUBAGENT_MODEL' not in mimo
        assert mimo['CLAUDE_CODE_AUTO_COMPACT_WINDOW'] == '1000000'
        assert 'CLAUDE_CODE_MAX_CONTEXT_TOKENS' not in mimo
        mimo_tp = presets['mimo_token']['env']
        assert mimo_tp['ANTHROPIC_BASE_URL'] == (
            'https://token-plan-cn.xiaomimimo.com/anthropic'
        )
        assert mimo_tp['ANTHROPIC_MODEL'] == 'mimo-v2.6-pro[1m]'
        assert mimo_tp['ANTHROPIC_DEFAULT_HAIKU_MODEL'] == 'mimo-v2.6-pro[1m]'
        assert 'CLAUDE_CODE_SUBAGENT_MODEL' not in mimo_tp
        # The two MiMo products MUST diverge on base URL.
        assert mimo['ANTHROPIC_BASE_URL'] != mimo_tp['ANTHROPIC_BASE_URL']
        # Token Plan clusters: one preset each, same config, own host.
        for pid, host in (
            (
                'mimo_token_sgp',
                'https://token-plan-sgp.xiaomimimo.com/anthropic',
            ),
            (
                'mimo_token_ams',
                'https://token-plan-ams.xiaomimimo.com/anthropic',
            ),
        ):
            env = presets[pid]['env']
            assert env['ANTHROPIC_BASE_URL'] == host
            assert {
                k: v for k, v in env.items() if k != 'ANTHROPIC_BASE_URL'
            } == {k: v for k, v in mimo_tp.items() if k != 'ANTHROPIC_BASE_URL'}

    async def test_profile_env_injection_roundtrip(self, admin_client):
        """Env vars round-trip into storage — but secret-classified
        keys come back MASKED from every read (stored secrets are
        write-only; see tests/workflow/test_wf_rest_secret_guard.py)."""
        env = {
            'ANTHROPIC_API_KEY': 'sk-test-key',
            'ANTHROPIC_BASE_URL': 'https://example.com',
        }
        r = await admin_client.post(
            '/api/profiles',
            json={
                'id': 'inject-test',
                'name': 'Inject',
                'env': env,
            },
        )
        assert r.status_code == 200

        # The stored env is exactly what was posted (storage, not API)
        stored = ProfileManager.get_profile('inject-test')
        assert stored['env'] == env

        # Read back via list: non-secret keys intact, the key masked
        r = await admin_client.get('/api/profiles')
        profile = next(
            p for p in r.json()['profiles'] if p['id'] == 'inject-test'
        )
        assert profile['env']['ANTHROPIC_BASE_URL'] == env['ANTHROPIC_BASE_URL']
        assert profile['env']['ANTHROPIC_API_KEY'] == '****-key'

    async def test_profile_used_in_task(self, admin_client, install_fake_agent):
        """Task creation uses default profile; agent receives it."""
        store_r = await admin_client.post(
            '/api/stores', json={'name': 'Profile Store'}
        )
        assert store_r.status_code == 200
        store_id = store_r.json()['id']

        r = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'Profile task',
                'store_id': store_id,
            },
        )
        assert r.status_code == 200
        task_id = r.json()['id']

        # Wait for pipeline to complete
        data = await wait_for_task(admin_client, task_id)
        assert data['status'] == 'completed'

        # Verify agent received the default profile_id
        calls = install_fake_agent.get_calls(task_id=task_id, action='run')
        assert len(calls) >= 1
        assert any(c.profile_id == 'default' for c in calls)


class TestDefaultProfile:
    async def test_set_default_profile(self, admin_client):
        """Set a custom profile as the user's default."""
        await admin_client.post(
            '/api/profiles',
            json={'id': 'my-prof', 'name': 'Mine', 'env': {}},
        )
        r = await admin_client.patch('/api/profiles/my-prof/set-default')
        assert r.status_code == 200
        assert r.json()['default_profile_id'] == 'my-prof'

        # Verify via /auth/me
        me = await admin_client.get('/api/auth/me')
        assert me.json()['default_profile_id'] == 'my-prof'

    async def test_set_default_nonexistent_404(self, admin_client):
        """Cannot set a nonexistent profile as default."""
        r = await admin_client.patch(
            '/api/profiles/no-such-profile/set-default'
        )
        assert r.status_code == 404

    async def test_delete_default_resets_to_builtin(self, admin_client):
        """Deleting the user's default profile resets to 'default'."""
        await admin_client.post(
            '/api/profiles',
            json={'id': 'del-def', 'name': 'Del Def', 'env': {}},
        )
        await admin_client.patch('/api/profiles/del-def/set-default')
        # Verify set
        me = await admin_client.get('/api/auth/me')
        assert me.json()['default_profile_id'] == 'del-def'

        # Delete it
        await admin_client.delete('/api/profiles/del-def')

        # Should reset to 'default'
        me2 = await admin_client.get('/api/auth/me')
        assert me2.json()['default_profile_id'] == 'default'


class TestProfileValidateEndpoint:
    """``POST /api/profiles/validate`` — the pre-save endpoint probe.

    The actual network round-trip is unit-tested in
    ``test_profile_validation.py``; here we pin the endpoint contract:
    always 200, verdict in the body, no persistence.
    """

    async def test_validate_ok_passthrough(self, admin_client, monkeypatch):
        async def fake(env, **kwargs):
            assert env['ANTHROPIC_MODEL'] == 'deepseek-v4-pro[1m]'
            return ProfileValidationResult(
                ok=True, reported_model='deepseek-v4-pro'
            )

        monkeypatch.setattr('app.routers.profiles.validate_profile_env', fake)
        r = await admin_client.post(
            '/api/profiles/validate',
            json={
                'env': {
                    'ANTHROPIC_BASE_URL': 'https://api.deepseek.com/anthropic',
                    'ANTHROPIC_AUTH_TOKEN': 'sk-x',
                    'ANTHROPIC_MODEL': 'deepseek-v4-pro[1m]',
                }
            },
        )
        assert r.status_code == 200
        body = r.json()
        assert body['ok'] is True
        assert body['reported_model'] == 'deepseek-v4-pro'

    async def test_validate_failure_is_200_with_reason(
        self, admin_client, monkeypatch
    ):
        async def fake(env, **kwargs):
            return ProfileValidationResult(
                ok=False, code='auth', error='authentication failed'
            )

        monkeypatch.setattr('app.routers.profiles.validate_profile_env', fake)
        r = await admin_client.post(
            '/api/profiles/validate',
            json={'env': {'ANTHROPIC_BASE_URL': 'https://x/anthropic'}},
        )
        # A bad config is a normal 200 verdict, not an HTTP error — the
        # frontend reads ``ok`` directly instead of branching on status.
        assert r.status_code == 200
        body = r.json()
        assert body['ok'] is False
        assert body['code'] == 'auth'
        assert 'authentication failed' in body['error']

    async def test_validate_does_not_persist(self, admin_client, monkeypatch):
        async def fake(env, **kwargs):
            return ProfileValidationResult(ok=True)

        monkeypatch.setattr('app.routers.profiles.validate_profile_env', fake)
        before = {
            p['id']
            for p in (await admin_client.get('/api/profiles')).json()[
                'profiles'
            ]
        }
        await admin_client.post(
            '/api/profiles/validate',
            json={
                'env': {'ANTHROPIC_BASE_URL': 'https://x/anthropic'},
                'id': 'should-not-be-created',
                'name': 'Ghost',
            },
        )
        after = {
            p['id']
            for p in (await admin_client.get('/api/profiles')).json()[
                'profiles'
            ]
        }
        assert before == after


class TestModelSourceEndpoint:
    """The live model list behind a preset's searchable picker."""

    async def test_unknown_source_is_404(self, admin_client):
        r = await admin_client.get(
            '/api/profiles/model-sources/no-such-source/models'
        )
        assert r.status_code == 404

    async def test_openrouter_models_shape(self, admin_client, monkeypatch):
        async def fake(source_id, *, client=None):
            assert source_id == 'openrouter'
            return [
                {
                    'id': 'vendor/vision',
                    'name': 'Vendor: Vision',
                    'context_length': 400000,
                    'vision': True,
                }
            ]

        monkeypatch.setattr('app.routers.profiles.list_models', fake)
        r = await admin_client.get(
            '/api/profiles/model-sources/openrouter/models'
        )
        assert r.status_code == 200
        body = r.json()
        assert [m['id'] for m in body['models']] == ['vendor/vision']
        assert body['models'][0]['vision'] is True

    async def test_openrouter_list_failure_is_502(
        self, admin_client, monkeypatch
    ):
        async def fake(source_id, *, client=None):
            raise ModelSourceError('could not list models')

        monkeypatch.setattr('app.routers.profiles.list_models', fake)
        r = await admin_client.get(
            '/api/profiles/model-sources/openrouter/models'
        )
        assert r.status_code == 502

    async def test_openrouter_preset_declares_its_source(self, admin_client):
        r = await admin_client.get('/api/profiles/presets')
        presets = r.json()['presets']
        assert presets['openrouter']['model_source'] == 'openrouter'
        assert (
            presets['openrouter']['env']['ANTHROPIC_BASE_URL']
            == 'https://openrouter.ai/api'
        )
