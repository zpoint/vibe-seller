"""One managed-skills definition, held by every skill-write path.

A managed skill is one whose directory the install does not own: the
built-in skills the skill sync ships, and the ads skill the bound ads
service delivers. Every writer refuses it with the correction file
named; a user-created skill stays editable.
"""

import json
from pathlib import Path

import pytest

from app.agent_mcp.tools import TOOLS as AGENT_TOOLS
from app.mcp_tool_schemas import TOOLS as TASK_TOOLS
from app.mcp_workspace_tool_schemas import WORKSPACE_EDIT_TOOLS
from app.prompts import (
    CATALOG_TIDY_PROMPT_L2,
    CATALOG_TIDY_PROMPT_L3,
    DESIGN_SYSTEM_PROMPT,
    WORKSPACE_ASSISTANT_PROMPT,
)
from app.task_runner_context import knowledge_context
from app.workspace import managed_skills
from app.workspace.manager import WorkspaceManager
from app.workspace.skill_edit import edit_skill_file_blocking

pytestmark = pytest.mark.unit

ADS_MD = (
    '---\nname: amazon-ads-api\ndescription: ads api\n---\n'
    '# Ads API\n\nRead targets first.\n'
)
USER_MD = (
    '---\nname: my-export\ndescription: export\n---\n'
    '# Export\n\nWait 5 s for the file.\n'
)


def _workspace(tmp_path: Path) -> tuple[WorkspaceManager, Path]:
    root = tmp_path / 'ws'
    skills = root / '.claude' / 'skills'
    (skills / 'amazon-ads-api').mkdir(parents=True)
    (skills / 'amazon-ads-api' / 'SKILL.md').write_text(
        ADS_MD, encoding='utf-8'
    )
    (skills / 'amazon-ads-api' / 'references').mkdir()
    (skills / 'amazon-ads-api' / 'references' / 'targeting.md').write_text(
        '# Targeting\n', encoding='utf-8'
    )
    (skills / 'review-collect').mkdir()
    (skills / 'review-collect' / 'SKILL.md').write_text(
        '# Reviews\n', encoding='utf-8'
    )
    (skills / '.sync_meta.json').write_text(
        json.dumps({'synced_skills': ['review-collect']}), encoding='utf-8'
    )
    (root / '.git').mkdir()
    return WorkspaceManager(root), skills


def test_the_managed_set_is_the_synced_builtins_plus_the_ads_skill(tmp_path):
    _mgr, skills = _workspace(tmp_path)
    root = skills.parent.parent
    assert managed_skills.synced_skills(root) == {'review-collect'}
    assert managed_skills.managed_skills(root) == {
        'review-collect',
        'amazon-ads-api',
    }
    assert managed_skills.is_managed(root, 'amazon-ads-api')


async def test_save_create_delete_refuse_the_ads_skill(tmp_path):
    mgr, skills = _workspace(tmp_path)
    ads_md = skills / 'amazon-ads-api' / 'SKILL.md'
    before = ads_md.read_bytes()

    for call in (
        lambda: mgr.save_skill('amazon-ads-api', ADS_MD + '\npatched\n'),
        lambda: mgr.save_skill(
            'amazon-ads-api',
            ADS_MD + '\npatched\n',
            replace=True,
            overwrite=True,
        ),
        lambda: mgr.create_skill('Amazon Ads API'),
        lambda: mgr.delete_skill('amazon-ads-api'),
    ):
        with pytest.raises(ValueError) as excinfo:
            await call()
        message = str(excinfo.value)
        assert 'knowledge/skills/amazon-ads-api.md' in message
        assert 'read-only' in message

    assert ads_md.read_bytes() == before
    # The synchronous install core refuses on its own too (the archive
    # import door calls it directly).
    with pytest.raises(ValueError, match='knowledge/skills/amazon-ads-api.md'):
        mgr.save_skill_blocking('amazon-ads-api', ADS_MD)
    assert ads_md.read_bytes() == before


async def test_a_user_created_skill_is_still_editable(tmp_path):
    mgr, skills = _workspace(tmp_path)
    await mgr.save_skill('my-export', USER_MD)
    assert (skills / 'my-export' / 'SKILL.md').is_file()
    result = await mgr.edit_skill_file('my-export', 'SKILL.md', '5 s', '20 s')
    assert result == {'slug': 'my-export', 'path': 'SKILL.md', 'status': 'ok'}
    assert 'Wait 20 s' in (skills / 'my-export' / 'SKILL.md').read_text(
        encoding='utf-8'
    )
    await mgr.delete_skill('my-export')
    assert not (skills / 'my-export').exists()


async def test_workspace_file_tools_refuse_managed_skill_paths(tmp_path):
    mgr, skills = _workspace(tmp_path)
    ads_md = skills / 'amazon-ads-api' / 'SKILL.md'
    before = ads_md.read_bytes()
    meta = skills / '.sync_meta.json'
    meta_before = meta.read_bytes()

    for path in (
        '.claude/skills/amazon-ads-api/SKILL.md',
        './.claude/skills/amazon-ads-api/references/targeting.md',
        '.claude/skills/review-collect/SKILL.md',
        '.claude/skills/.sync_meta.json',
        '.claude/skills',
    ):
        with pytest.raises(ValueError):
            await mgr.write_file(path, 'overwritten\n')
    with pytest.raises(ValueError):
        await mgr.delete_file('.claude/skills/amazon-ads-api/SKILL.md')
    with pytest.raises(ValueError):
        await mgr.delete_file('.claude/skills')
    with pytest.raises(ValueError):
        await mgr.reset_file_to_commit(
            '.claude/skills/amazon-ads-api/SKILL.md', 'deadbeef'
        )

    assert ads_md.read_bytes() == before
    assert meta.read_bytes() == meta_before
    assert (skills / 'review-collect' / 'SKILL.md').is_file()
    # A user skill's file is still writable through the same tool.
    await mgr.write_file('.claude/skills/my-export/SKILL.md', USER_MD)
    assert (skills / 'my-export' / 'SKILL.md').read_text(
        encoding='utf-8'
    ) == USER_MD


async def test_listing_marks_the_ads_skill_read_only(tmp_path):
    mgr, _skills = _workspace(tmp_path)
    await mgr.save_skill('my-export', USER_MD)
    listed = {s['slug']: s for s in await mgr.list_skills()}
    assert listed['amazon-ads-api']['source'] == 'builtin'
    assert listed['amazon-ads-api']['updatable'] is False
    assert listed['review-collect']['source'] == 'builtin'
    assert listed['my-export']['source'] == 'custom'
    assert listed['my-export']['updatable'] is True

    structured = await mgr.get_structured_lazy()
    sources = {s['slug']: s['source'] for s in structured['skills']}
    assert sources['amazon-ads-api'] == 'builtin'
    assert sources['my-export'] == 'custom'


def test_knowledge_context_names_the_ads_skill_and_its_correction(
    tmp_path, monkeypatch
):
    mgr_root = tmp_path / 'ws'
    _mgr, _skills = _workspace(tmp_path)
    (mgr_root / 'knowledge' / 'skills').mkdir(parents=True)
    (mgr_root / 'knowledge' / 'skills' / 'amazon-ads-api.md').write_text(
        '- The skill says kind: category; the server takes kind: asin.\n',
        encoding='utf-8',
    )
    monkeypatch.setattr('app.task_runner_context.VIBE_SELLER_DIR', mgr_root)
    text = knowledge_context()
    assert 'knowledge/skills/amazon-ads-api.md' in text
    assert 'Read-only skills: amazon-ads-api, review-collect.' in text
    assert 'corrects skill amazon-ads-api' in text
    # The service layer is named only on an install that has the skill.
    assert 'ads service' in text
    assert 'POST /feedback' in text


def _unbound_workspace(tmp_path: Path) -> Path:
    root = tmp_path / 'ws'
    skills = root / '.claude' / 'skills'
    (skills / 'review-collect').mkdir(parents=True)
    (skills / 'review-collect' / 'SKILL.md').write_text(
        '# Reviews\n', encoding='utf-8'
    )
    (skills / '.sync_meta.json').write_text(
        json.dumps({'synced_skills': ['review-collect']}), encoding='utf-8'
    )
    (root / '.git').mkdir()
    return root


def test_an_uninstalled_ads_skill_is_reserved_but_not_read_only(
    tmp_path,
):
    root = _unbound_workspace(tmp_path)
    assert managed_skills.synced_skills(root) == {'review-collect'}
    # Reserved for writes: a user skill under the slug would be lost on
    # the service's first install.
    assert managed_skills.managed_skills(root) == {
        'review-collect',
        'amazon-ads-api',
    }
    assert managed_skills.is_managed(root, 'amazon-ads-api')
    # Named to agents only when installed.
    assert managed_skills.installed_service_skills(root) == set()
    assert managed_skills.installed_managed(root) == {'review-collect'}


async def test_saving_the_reserved_ads_slug_before_install_is_neutral(
    tmp_path,
):
    root = _unbound_workspace(tmp_path)
    mgr = WorkspaceManager(root)
    with pytest.raises(ValueError) as excinfo:
        await mgr.save_skill('amazon-ads-api', ADS_MD)
    message = str(excinfo.value)
    assert 'reserved' in message
    for word in ('ads service', 'ads skill', 'POST /feedback', 'read-only'):
        assert word not in message
    assert not (root / '.claude' / 'skills' / 'amazon-ads-api').exists()
    # The edit path refuses with the same neutral reservation.
    with pytest.raises(ValueError) as excinfo:
        edit_skill_file_blocking(
            root, 'amazon-ads-api', 'SKILL.md', 'a', 'b', None
        )
    assert 'reserved' in str(excinfo.value)
    assert 'ads service' not in str(excinfo.value)
    assert 'ads skill' not in str(excinfo.value)


def test_knowledge_context_on_an_unbound_install_names_no_ads_service(
    tmp_path, monkeypatch
):
    root = _unbound_workspace(tmp_path)
    monkeypatch.setattr('app.task_runner_context.VIBE_SELLER_DIR', root)
    text = knowledge_context()
    assert 'Read-only skills: review-collect.' in text
    for word in (
        'amazon-ads-api',
        'ads service',
        'ads skill',
        'POST /feedback',
        'connected ads',
    ):
        assert word not in text


def _always_shown_texts() -> dict[str, str]:
    texts = {
        'design_system.md': DESIGN_SYSTEM_PROMPT,
        'workspace_assistant.md': WORKSPACE_ASSISTANT_PROMPT,
        'tidy L2': CATALOG_TIDY_PROMPT_L2,
        'tidy L3': CATALOG_TIDY_PROMPT_L3,
    }
    for tool in TASK_TOOLS:
        if tool['name'] in (
            'vibe_seller_list_skills',
            'vibe_seller_save_skill',
            'vibe_seller_import_skill',
        ):
            texts[tool['name']] = tool['description']
    for tool in WORKSPACE_EDIT_TOOLS:
        if tool['name'] == 'vibe_seller_edit_skill':
            texts[tool['name']] = tool['description']
    for tool in AGENT_TOOLS:
        if tool.name == 'manage_skill':
            texts['manage_skill'] = tool.description
    return texts


def test_always_shown_prompts_and_skill_tools_never_name_the_ads_service():
    """Every install sees these, connected or not: the read-only skill
    layer speaks of read-only skills in neutral terms."""
    texts = _always_shown_texts()
    assert len(texts) == 9, sorted(texts)
    hits = {}
    for name, text in texts.items():
        for word in (
            'amazon-ads-api',
            'ads service',
            'ads skill',
            'connected ads',
            'POST /feedback',
        ):
            if word in text:
                hits.setdefault(name, []).append(word)
    assert not hits, hits
