import asyncio
import mimetypes
import re

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app import (
    ads_routing,
    knowledge_contract,
    skill_fetch,
    skill_install,
    skill_uploads,
)
from app.ai.stop_gates import forget_attempt, record_attempt
from app.auth import get_current_user
from app.browser.wrapper import validate_store_slug
from app.database import get_db
from app.models.schedule import Schedule
from app.models.schedule_constants import StalenessCheck
from app.models.store import Store
from app.models.task import Task
from app.models.user import User
from app.schemas.workspace import (
    DeleteLinesRequest,
    FileAppendRequest,
    FileEditRequest,
    FileResetRequest,
    FileWriteRequest,
    SkillCreateRequest,
    SkillFileEditRequest,
    SkillImportUrlRequest,
    SkillSaveRequest,
    StoreProfileCreateRequest,
)
from app.uploads import INLINE_SERVE_TYPES
from app.workspace import agent_files, corrections
from app.workspace.catalog_validation import (
    assemble_store_catalog,
    canonical_rel,
    catalog_problems,
    catalog_rejection,
)
from app.workspace.knowledge_sync import knowledge_sync
from app.workspace.manager import workspace_manager

router = APIRouter(prefix='/api/workspace', tags=['workspace'])


@router.get('/tree')
async def list_tree(_user: User = Depends(get_current_user)):
    return await workspace_manager.list_tree()


async def structured_payload(
    _user: User = Depends(get_current_user),
) -> dict:
    """The FULL workspace listing — the in-task MCP
    ``workspace_file action=structured`` contract: one code path, one
    contract (a dict), every run-data file included, unchanged shape.
    Kept as a seam (not called by the HTTP route) because the workflow
    tests patch ``app.routers.workspace.workspace_manager`` — a direct
    manager call from the MCP adapter would bypass the mock and read
    the developer's real workspace in tests."""
    return await workspace_manager.get_structured()


@router.get('/structured')
async def get_structured(user: User = Depends(get_current_user)):
    """Return workspace data grouped by section for the UI.

    The LAZY shape: run data is listed as folders with counts
    (``data_folders``); a folder's files load on expand through
    ``/store-data/files``. The walk runs in a thread (one per request,
    pre-existing shape); the payload is folders-only, so serialization
    on the loop is bounded by the folder count.
    """
    return await workspace_manager.get_structured_lazy()


@router.get('/store-data/files')
async def store_data_files(
    path: str = Query(...), _user: User = Depends(get_current_user)
):
    """The files of ONE run-data folder — the lazy listing's expand.

    A pure read like every knowledge-page path: no git, no venv, no
    locks, no writes. ``404`` when the folder vanished between list
    and expand (the client silently refreshes the top list — normal,
    not an error); ``200`` with ``error: 'unreadable'`` when it exists
    but cannot be listed (the client shows that row's message).
    """
    try:
        return await asyncio.to_thread(
            workspace_manager.list_run_data_folder, path
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f'Folder not found: {path}')
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


#: The largest file the knowledge page previews. A bigger one is only
#: offered for download (``/file/raw`` streams it): reading it whole
#: into one response stalls the server and can hang the browser tab.
PREVIEW_LIMIT_BYTES = 50 * 1024 * 1024


async def _file_size(path: str) -> int:
    """Size of a workspace file, without reading it (stat in a thread)."""
    return await asyncio.to_thread(
        lambda: workspace_manager.resolve_file(path).stat().st_size
    )


@router.get('/file/meta')
async def file_meta(
    path: str = Query(...), _user: User = Depends(get_current_user)
):
    """Whether the page may preview a file: its size, never its content."""
    try:
        size = await _file_size(path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f'File not found: {path}')
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {
        'path': path,
        'size': size,
        'previewable': size <= PREVIEW_LIMIT_BYTES,
        'limit': PREVIEW_LIMIT_BYTES,
    }


@router.get('/file')
async def read_file(
    path: str = Query(...), _user: User = Depends(get_current_user)
):
    try:
        size = await _file_size(path)
        if size > PREVIEW_LIMIT_BYTES:
            raise HTTPException(
                status_code=413,
                detail={
                    'code': 'file_too_large',
                    'size': size,
                    'limit': PREVIEW_LIMIT_BYTES,
                },
            )
        content = await workspace_manager.read_file(path)
        return {'path': path, 'content': content}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f'File not found: {path}')
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# Inline rendering is restricted to types that can't script under the
# app origin (NOT text/html, NOT image/svg+xml) — anything else is a
# stored-XSS vector via agent/merchant-written workspace files and is
# served as an attachment instead.
_INLINE_SAFE_TYPES = INLINE_SERVE_TYPES


@router.get('/file/raw')
async def read_file_raw(
    path: str = Query(...), _user: User = Depends(get_current_user)
):
    """Raw bytes with a guessed content type — for binary viewers
    (xlsx/pdf/zip) and text the JSON endpoint can't decode."""
    try:
        file_path = workspace_manager.resolve_file(path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f'File not found: {path}')
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    media_type, _ = mimetypes.guess_type(file_path.name)
    media_type = media_type or 'application/octet-stream'
    disposition = 'inline' if media_type in _INLINE_SAFE_TYPES else 'attachment'
    return FileResponse(
        file_path,
        media_type=media_type,
        filename=file_path.name,
        content_disposition_type=disposition,
    )


async def _agent_write_error(
    db: AsyncSession,
    task_id: str,
    path: str,
    *,
    append: bool,
    delete: bool = False,
) -> str | None:
    """The rules a task's write to knowledge is held to, one round each.

    - A correction file (``knowledge/skills/``) a WRITE creates or
      extends must name a shipped skill or ``knowledge/project/`` file
      (app/workspace/corrections.py), so a later task can find it from
      what it corrects. A DELETE is not name-checked: an orphan
      correction — its skill was uninstalled — is exactly what the
      global tidy must be able to remove.
    - A catalog-sync run writes only its own tier
      (:func:`app.knowledge_contract.tier_error`): the global run owns
      ``knowledge/``; a store's run never writes it, except appending
      to a correction file while its scope still owes the one-time
      reorganisation.
    """
    rel = await _rel(path)
    if not delete:
        err = await asyncio.to_thread(
            corrections.name_error, workspace_manager.root, rel
        )
        if err:
            return err
    task = await db.get(Task, task_id)
    if task is None or not task.schedule_id:
        return None
    schedule = await db.get(Schedule, task.schedule_id)
    if not schedule or schedule.staleness_check != StalenessCheck.CATALOG:
        return None
    slug = None
    if task.store_id is not None:
        store = await db.get(Store, task.store_id)
        slug = store.slug if store else ''
    reorg = await knowledge_contract.needs_cleanup(
        db, knowledge_contract.cleanup_scope(task.store_id)
    )
    return knowledge_contract.tier_error(rel, slug, append=append, reorg=reorg)


@router.put('/file')
async def write_file(
    path: str = Query(...),
    body: FileWriteRequest = ...,
    task_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    rel = await _rel(path)
    async with agent_files.path_lock(rel):
        return await _write_file_locked(path, rel, body, task_id, db)


async def _rel(path: str) -> str:
    """The workspace-relative file *path* lands on (agent_files rules)."""
    return await asyncio.to_thread(
        agent_files.canonical, workspace_manager.root, path
    )


async def _read_or_none(path: str) -> str | None:
    try:
        return await workspace_manager.read_file(path)
    except FileNotFoundError:
        return None


async def _write_file_locked(
    path: str,
    rel: str,
    body: FileWriteRequest,
    task_id: str | None,
    db: AsyncSession,
):
    try:
        if task_id and not path.endswith('CATALOG.md'):
            err = await _agent_write_error(db, task_id, path, append=False)
            if err:
                raise ValueError(err)
        if task_id:
            # A task agent never leaves a system file empty
            # (app/workspace/agent_files.py).
            err = agent_files.empty_error(rel, body.content)
            if err:
                raise ValueError(err)
        # Enforce the catalog contract at the write boundary: a tier
        # CATALOG.md that drops a file, breaks the table format,
        # carries another store's rows, or stubs a substantive file is
        # rejected naming the rows to fix. See catalog_validation.
        content = body.content
        if path.endswith('CATALOG.md'):
            # The tier is decided by the file the write lands on, not by
            # how the caller spelled it: `./stores/<s>/CATALOG.md` and
            # `stores//<s>/CATALOG.md` are the same tier catalog, and a
            # round key per spelling would be one round per spelling.
            rel = canonical_rel(path)
            if rel is None:
                raise ValueError(
                    f'{path} cannot be read as a tier catalog: write it as '
                    'knowledge/CATALOG.md or stores/<slug>/CATALOG.md.'
                )
            store_catalog = re.fullmatch(r'stores/([^/]+)/CATALOG\.md', rel)
            if store_catalog:
                # A store catalog is assembled: the L2 rows are copied
                # by the server, not the writer, so the copy cannot
                # drift (catalog_validation.assemble_store_catalog).
                content = await asyncio.to_thread(
                    assemble_store_catalog,
                    workspace_manager.root,
                    store_catalog.group(1),
                    content,
                )
            hard, content_errors = await asyncio.to_thread(
                catalog_problems,
                rel,
                content,
                root=workspace_manager.root,
                resolve_file=workspace_manager.resolve_file,
            )
            # Rows outside the tier are always refused; the content rules
            # are told once, and a second write goes through as written.
            writer, gate = task_id or 'workspace', f'catalog:{rel}'
            if hard or (content_errors and record_attempt(writer, gate) == 1):
                raise ValueError(catalog_rejection(rel, hard + content_errors))
            # A write that only went through because its round was spent
            # keeps the round spent: forgetting it here told the same
            # content rule again on the third write. Only a write the
            # rules had nothing to say about starts a new episode.
            if not content_errors:
                forget_attempt(writer, gate)
        await workspace_manager.write_file(path, content)
        return {'path': path, 'status': 'ok'}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _not_a_catalog(path: str, tool: str) -> None:
    if path.endswith('CATALOG.md'):
        # A catalog is written whole and validated as a table; a partial
        # change would bypass that check.
        raise HTTPException(
            status_code=400,
            detail=(
                f'{tool} does not change CATALOG.md: write it whole with '
                'vibe_seller_write_workspace_file.'
            ),
        )


async def _save_agent_change(
    db: AsyncSession,
    path: str,
    rel: str,
    new: str,
    task_id: str | None,
    *,
    append: bool = False,
) -> None:
    """Write a read-modify-write result through every agent rule."""
    if task_id:
        err = agent_files.empty_error(rel, new)
        if err:
            raise HTTPException(status_code=400, detail=err)
        err = await _agent_write_error(db, task_id, path, append=append)
        if err:
            raise HTTPException(status_code=400, detail=err)
    try:
        await workspace_manager.write_file(path, new)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post('/file/append')
async def append_file(
    path: str = Query(...),
    body: FileAppendRequest = ...,
    task_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Add text to the end of a file, creating it if needed.

    The way to ADD to notes: what is there is never retyped, so it can
    never be lost (app/workspace/agent_files.py).
    """
    _not_a_catalog(path, 'Append')
    if not body.content.strip():
        raise HTTPException(status_code=400, detail='content is empty.')
    rel = await _rel(path)
    async with agent_files.path_lock(rel):
        try:
            old = await _read_or_none(path)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        new = agent_files.appended(old, body.content)
        await _save_agent_change(db, path, rel, new, task_id, append=True)
    return {
        'path': path,
        'status': 'ok',
        'line_count': agent_files.line_count(new),
    }


@router.post('/file/edit')
async def edit_file(
    path: str = Query(...),
    body: FileEditRequest = ...,
    task_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Replace one exact passage of a file (Claude Code's Edit)."""
    _not_a_catalog(path, 'Edit')
    rel = await _rel(path)
    async with agent_files.path_lock(rel):
        try:
            old = await workspace_manager.read_file(path)
            new = agent_files.edited(
                rel, old, body.old_string, body.new_string, body.replace_all
            )
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f'Not found: {path}')
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        await _save_agent_change(db, path, rel, new, task_id)
    return {
        'path': path,
        'status': 'ok',
        'line_count': agent_files.line_count(new),
    }


@router.post('/file/delete-lines')
async def delete_lines(
    path: str = Query(...),
    body: DeleteLinesRequest = ...,
    task_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Remove whole lines from a file without the caller rewriting it.

    A note cleanup only drops passages; making the model retype a long
    file to do that slips (see app/mcp_workspace_tool_schemas.py). The
    server deletes the named 1-based inclusive ranges itself, and only
    from the file as the caller read it.
    """
    if path.endswith('CATALOG.md'):
        # A catalog is rewritten whole and validated as a table; line
        # deletion would bypass that check.
        raise HTTPException(
            status_code=400,
            detail='Write CATALOG.md with vibe_seller_write_workspace_file.',
        )
    rel = await _rel(path)
    async with agent_files.path_lock(rel):
        return await _delete_lines_locked(path, rel, body, task_id, db)


async def _delete_lines_locked(
    path: str,
    rel: str,
    body: DeleteLinesRequest,
    task_id: str | None,
    db: AsyncSession,
):
    try:
        old = await workspace_manager.read_file(path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f'Not found: {path}')
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    lines = old.split('\n')
    if old.endswith('\n'):
        lines = lines[:-1]
    if body.line_count != len(lines):
        raise HTTPException(
            status_code=409,
            detail=(
                f'{path} has {len(lines)} lines now, not {body.line_count}; '
                're-read it and give the ranges again.'
            ),
        )
    drop: set[int] = set()
    for first, last in body.ranges:
        if not 1 <= first <= last <= len(lines):
            raise HTTPException(
                status_code=400,
                detail=(
                    f'range [{first}, {last}] is outside lines 1-{len(lines)}'
                ),
            )
        drop.update(range(first, last + 1))
    kept = [ln for i, ln in enumerate(lines, 1) if i not in drop]
    new = '\n'.join(kept) + ('\n' if kept and old.endswith('\n') else '')
    await _save_agent_change(db, path, rel, new, task_id)
    return {'path': path, 'status': 'ok', 'deleted_lines': len(drop)}


@router.delete('/file')
async def delete_file(
    path: str = Query(...),
    task_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Delete a file (the editor), or one knowledge file (an agent).

    An agent (``task_id`` set) deletes one file under ``stores/`` or
    ``knowledge/`` that it has emptied of meaning — after moving its
    passages elsewhere — never a directory and never a system file
    (app/workspace/agent_files.py).
    """
    if task_id:
        rel = await _rel(path)
        err = agent_files.delete_error(rel)
        if err is None and await asyncio.to_thread(
            lambda: (workspace_manager.root / rel).is_dir()
        ):
            err = f'`{path}` is a directory: delete files one at a time.'
        if err is None:
            # The tier rules still apply to a delete; the correction
            # NAME rule does not (an orphan correction is deletable).
            err = await _agent_write_error(
                db, task_id, path, append=False, delete=True
            )
        if err:
            raise HTTPException(status_code=400, detail=err)
    try:
        await workspace_manager.delete_file(path)
        return {'path': path, 'status': 'deleted'}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f'Not found: {path}')
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get('/skills')
async def list_skills(
    task_id: str | None = Query(None),
    _user: User = Depends(get_current_user),
):
    """List skills as {slug, name, description, source, updatable}.

    Used by the save-skill flow to decide whether to extend an
    existing user-space skill or create a new one. Asked from inside a
    task, the list leaves out the skills routed away from that task's
    workspace (``ads_routing``): a store not bound to the ads service
    must not be shown the API skill — observed, an agent that saw it
    listed spent minutes probing whether its store was authorized.
    """
    skills = await workspace_manager.list_skills()
    barred = ads_routing.excluded(task_id)
    return [s for s in skills if s.get('slug') not in barred]


@router.put('/skills/{slug}')
async def save_skill(
    slug: str,
    body: SkillSaveRequest,
    _user: User = Depends(get_current_user),
):
    """Create or extend a user-space skill (upsert).

    One call writes the whole skill — SKILL.md, text ``files``,
    base64 ``files_bin``, and the ``executables`` bit list.
    ``replace=True`` installs the tree wholesale (import semantics)
    and refuses to clobber an existing user skill without
    ``overwrite=True``; the default merges, keeping files the call
    does not carry. Built-in slugs are rejected by the manager (they
    are read-only).
    """
    try:
        return await workspace_manager.save_skill(
            slug,
            body.skill_md,
            body.files or None,
            body.files_bin or None,
            body.executables or None,
            body.origin_url,
            body.replace,
            body.overwrite,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post('/skills/{slug}/edit')
async def edit_skill_file(
    slug: str,
    body: SkillFileEditRequest,
    task_id: str | None = Query(None),
    _user: User = Depends(get_current_user),
):
    """Replace one passage in a file of a non-built-in skill.

    The agent's fix to a skill that is its user's (own, imported, or an
    integration's): built-in skills are refused — their corrections
    live in ``knowledge/skills/``. With ``task_id`` the task's own copy
    of the skill changes too, so the agent can run the fix at once.
    """
    try:
        return await workspace_manager.edit_skill_file(
            slug, body.path, body.old_text, body.new_text, task_id
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post('/skill')
async def create_skill(
    body: SkillCreateRequest, _user: User = Depends(get_current_user)
):
    if body.name.startswith('_'):
        raise HTTPException(
            status_code=400,
            detail=f'Skill names starting with _ are reserved: {body.name}',
        )
    try:
        rel_path = await workspace_manager.create_skill(
            body.name,
            body.description,
            origin_url=body.origin_url,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {'path': rel_path, 'status': 'created'}


@router.delete('/skills/{slug}')
async def delete_skill(
    slug: str,
    _user: User = Depends(get_current_user),
):
    if slug.startswith('_'):
        raise HTTPException(
            status_code=400,
            detail='Cannot delete built-in skills',
        )
    try:
        await workspace_manager.delete_skill(slug)
    except FileNotFoundError:
        raise HTTPException(
            status_code=404,
            detail=f'Skill not found: {slug}',
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {'slug': slug, 'status': 'deleted'}


def _import_http_exception(exc: Exception) -> HTTPException:
    """The HTTP conversion of the ONE shared refusal description
    (`skill_install.describe_refusal`) — the door only converts the
    TYPE; codes and messages are decided once, in the pipeline."""
    status, message = skill_install.describe_refusal(exc)
    return HTTPException(status, message)


@router.post('/skills/import-local')
async def import_local_skill(
    request: Request,
    slug: str | None = Query(None),
    overwrite: bool = Query(False),
    origin_url: str = Query(''),
    _user: User = Depends(get_current_user),
):
    """Install a skill DIRECTORY the caller packed: the raw body is a
    tar.gz of the directory (``app.skill_pack`` builds it in the
    in-task MCP process — the only sender this route speaks to).

    The bytes arrive exactly as a presigned upload would: the thin
    adapter calls ``skill_install.install_stream`` (mint → stream to
    staging with the same caps → ``import_staged``). The server never
    reads a caller-named filesystem path itself — the caller reads
    its own disk and sends an archive, so a skill import can only
    ever touch the workspace, never an arbitrary source path.
    """
    try:

        async def chunks():
            async for chunk in request.stream():
                yield chunk

        return await skill_install.install_stream(
            workspace_manager,
            str(_user.id),
            chunks(),
            request.headers.get('content-type') or 'application/gzip',
            slug=slug,
            origin_url=origin_url,
            overwrite=overwrite,
        )
    except (skill_uploads.UploadError, ValueError) as exc:
        raise _import_http_exception(exc)


@router.post('/skills/import-url')
async def import_skill_url(
    body: SkillImportUrlRequest,
    _user: User = Depends(get_current_user),
):
    """Install a skill FROM A URL — a GitHub tree/blob URL of a skill
    folder or a direct archive URL (.tar.gz/.zip/.skill).

    The SERVER fetches it (no LLM in the byte path; scheme, address,
    redirect, size and time guards in ``app.skill_fetch``); this door
    is one call: ``skill_fetch.install_url`` = open_archive_stream
    into the shared ``install_stream`` sequence, ``origin_url``
    defaulting to the URL so the skill lists as imported."""
    try:
        return await skill_fetch.install_url(
            workspace_manager,
            str(_user.id),
            body.url,
            slug=body.slug,
            overwrite=body.overwrite,
        )
    except (skill_uploads.UploadError, ValueError) as exc:
        raise _import_http_exception(exc)


@router.post('/store-profile')
async def create_store_profile(
    body: StoreProfileCreateRequest, _user: User = Depends(get_current_user)
):
    try:
        validate_store_slug(body.slug)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    rel_path = await workspace_manager.create_store_profile(
        body.slug,
        body.name,
        body.platform,
        body.country,
        body.backend,
    )
    return {'path': rel_path, 'status': 'created'}


@router.get('/file/history')
async def file_history(
    path: str = Query(...),
    max_count: int = Query(50),
    _user: User = Depends(get_current_user),
):
    """Get git commit history for a workspace file."""
    try:
        history = await workspace_manager.file_history(path, max_count)
        return {'path': path, 'commits': history}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f'File not found: {path}')
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get('/file/version')
async def file_version(
    path: str = Query(...),
    commit: str = Query(...),
    _user: User = Depends(get_current_user),
):
    """Get file content at a specific git commit."""
    try:
        content = await workspace_manager.file_at_commit(path, commit)
        return {'path': path, 'commit': commit, 'content': content}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post('/file/reset')
async def reset_file(
    body: FileResetRequest,
    _user: User = Depends(get_current_user),
):
    """Reset a file to a specific git commit version."""
    try:
        await workspace_manager.reset_file_to_commit(body.path, body.commit)
        return {'path': body.path, 'commit': body.commit, 'status': 'ok'}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get('/knowledge/sync-status')
async def knowledge_sync_status(_user: User = Depends(get_current_user)):
    """Compare the packaged knowledge tree with the workspace copy.

    Content status, not schedule status: "is what is on disk what this
    release ships?". WHEN a sync last ran, and what upstream version it
    holds, is GET /api/sync/status.
    """
    return knowledge_sync.get_sync_status()
