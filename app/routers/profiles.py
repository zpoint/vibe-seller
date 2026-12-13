"""API endpoints for AI profile management."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app import telemetry
from app.ai import ai_readiness
from app.ai.context_window import window_missing
from app.ai.model_sources import MODEL_SOURCES, ModelSourceError, list_models
from app.ai.profile_validation import validate_profile_env
from app.ai.profiles import (
    DEFAULT_PROFILE_ID,
    ProfileManager,
    custom_profile_labels,
    profile_host,
    profile_kind,
)
from app.auth import get_current_user
from app.database import get_db
from app.models.schedule import Schedule
from app.models.user import User
from app.telemetry_events import TelemetryEvent

router = APIRouter(prefix='/api/profiles', tags=['profiles'])


@router.get('')
async def list_profiles(_user: User = Depends(get_current_user)):
    """List all available AI profiles.

    ``context_window_missing`` flags a non-Claude profile the upgrade
    could not fill (a model the catalog does not know): its long tasks
    can outgrow the model, so the list asks the user to set it.
    """
    return {
        'profiles': [
            {**p, 'context_window_missing': window_missing(p.get('env') or {})}
            for p in ProfileManager.list_profiles()
        ]
    }


@router.post('')
async def create_profile(
    data: dict,
    _user: User = Depends(get_current_user),
):
    """Create a new AI profile."""
    try:
        existing_count = len(ProfileManager.list_profiles())
        profile = ProfileManager.create_profile(
            profile_id=data['id'],
            name=data['name'],
            env=data.get('env', {}),
            description=data.get('description', ''),
            load_global_mcp=data.get('load_global_mcp', False),
        )
        telemetry.send(
            TelemetryEvent.AI_PROFILE_CREATED,
            {
                'provider_kind': profile_kind(profile),
                'ai_provider_host': profile_host(profile),
                'is_first_profile': existing_count <= 1,
                'has_global_mcp': bool(profile.get('load_global_mcp')),
                **custom_profile_labels(profile),
            },
        )
        return profile
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.put('/{profile_id}')
async def update_profile(
    profile_id: str,
    data: dict,
    _user: User = Depends(get_current_user),
):
    """Update an AI profile."""
    try:
        profile = ProfileManager.update_profile(profile_id, data)
        return profile
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete('/{profile_id}')
async def delete_profile(
    profile_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete an AI profile."""
    try:
        kind = profile_kind(ProfileManager.get_profile(profile_id))
        ProfileManager.delete_profile(profile_id)
        # Reset user default if they were using the deleted profile
        user = await db.get(User, current_user.id)
        if user and user.default_profile_id == profile_id:
            user.default_profile_id = 'default'
            user.updated_at = datetime.now(UTC).isoformat()
            await db.commit()
        telemetry.send(
            TelemetryEvent.AI_PROFILE_DELETED, {'provider_kind': kind}
        )
        return {'ok': True}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.patch('/{profile_id}/set-default')
async def set_default_profile(
    profile_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Set a profile as the user's default."""
    # Verify the profile exists
    profile = ProfileManager.get_profile(profile_id)
    if not profile:
        raise HTTPException(status_code=404, detail='Profile not found')
    user = await db.get(User, current_user.id)
    if not user:
        raise HTTPException(status_code=404, detail='User not found')
    user.default_profile_id = profile_id
    user.updated_at = datetime.now(UTC).isoformat()
    schedules_synced = 0
    if user.sync_profile_to_schedules:
        # Opt-in pref: re-pin the user's schedules that carry a
        # concrete ai_profile_id so they move to the new default too.
        # Rows holding 'default'/NULL already inherit the live default
        # via resolve_schedule_profile() and are deliberately
        # untouched; other users' schedules are out of scope.
        result = await db.execute(
            update(Schedule)
            .where(
                Schedule.created_by == user.id,
                Schedule.ai_profile_id.is_not(None),
                Schedule.ai_profile_id != DEFAULT_PROFILE_ID,
            )
            .values(ai_profile_id=profile_id)
        )
        schedules_synced = result.rowcount
    await db.commit()
    telemetry.send(
        TelemetryEvent.AI_PROFILE_DEFAULT_SET,
        {'provider_kind': profile_kind(profile)},
    )
    return {
        'ok': True,
        'default_profile_id': profile_id,
        'schedules_synced': schedules_synced,
    }


@router.post('/validate')
async def validate_profile(
    data: dict,
    _user: User = Depends(get_current_user),
):
    """Probe a profile's endpoint config without persisting anything.

    The Settings UI hits this on save so an unreachable base URL, a
    wrong/expired key, or a model id the provider has retired is caught
    on the config page rather than on the next agent run. Always returns
    200 — the verdict is the body's ``ok`` flag (with ``code``/``error``
    for display and ``reported_model`` echoed back on success).

    An optional ``profile_id`` names the profile being EDITED: the
    secret guard restores masked secret values in ``env`` against that
    profile's stored env before the probe runs (see
    ``app/rest_secret_guard.py``), so saving an edit with an untouched
    key validates the stored key, not the mask. Creation probes send
    no ``profile_id`` and must carry the real key.
    """
    result = await validate_profile_env(data.get('env') or {})
    return result.to_dict()


@router.get('/readiness')
async def get_readiness(_user: User = Depends(get_current_user)):
    """``{ready}``: false means the UI shows the set-up-AI prompt
    (``app/ai/ai_readiness.py``)."""
    return {'ready': await ai_readiness.ai_ready()}


@router.get('/presets')
async def get_provider_presets(
    _user: User = Depends(get_current_user),
):
    """Get hardcoded provider presets (DeepSeek, MiniMax, etc.)."""
    return {'presets': ProfileManager.get_provider_presets()}


@router.get('/model-sources/{source}/models')
async def get_model_source_models(
    source: str,
    _user: User = Depends(get_current_user),
):
    """A preset's live model list (``model_source`` in the catalog).

    Serves the picker for presets that carry a whole vendor catalog
    (OpenRouter): the models that vendor serves on its
    Anthropic-compatible endpoint, fetched from the vendor's public
    list, disk-cached, and refreshed past its TTL. The free-text model
    field accepts any id regardless — this is a convenience list, and
    the save-time probe remains the gate.
    """
    if source not in MODEL_SOURCES:
        raise HTTPException(status_code=404, detail='Unknown model source')
    try:
        models = await list_models(source)
    except ModelSourceError as e:
        # The picker falls back to the preset's static shortlist; the
        # reason travels for the UI to hint at.
        raise HTTPException(status_code=502, detail=str(e)) from e
    return {'models': models}
