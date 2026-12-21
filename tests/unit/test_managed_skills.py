"""One managed-skills definition, held by every skill-write path.

A managed skill is one whose directory the install does not own: the
built-in skills the skill sync ships, and the ads skill the bound ads
service delivers. Every writer refuses it with the correction file
named; a user-created skill stays editable.
"""

import json
from pathlib import Path

import pytest

from app.task_runner_context import knowledge_context
from app.workspace import managed_skills
from app.workspace.manager import WorkspaceManager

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
