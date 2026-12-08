"""Schedule attachment routes: stage a file, download one.

A staged file is attached by naming its id when the schedule is saved
(``attachment_ids`` on create / edit); see app/schedule_attachments.
"""

import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.schedule_attachment import ScheduleAttachment
from app.models.user import User
from app.schedule_attachments import stage_upload, staged
from app.uploads import serve_file

router = APIRouter(
    prefix='/api/schedule-attachments', tags=['schedule-attachments']
)


@router.post('/staged', status_code=201)
async def stage_attachment(
    file: UploadFile,
    _user: User = Depends(get_current_user),
):
    """Stage a file for a schedule; save the schedule with its id."""
    return (await stage_upload(file)).public()


@router.get('/staged/{staged_id}')
async def download_staged(
    staged_id: str,
    _user: User = Depends(get_current_user),
):
    item = await asyncio.to_thread(staged, staged_id)
    if item is None:
        raise HTTPException(status_code=404, detail='Attachment not found')
    return serve_file(item.path, item.file_name, item.file_type)


@router.get('/{attachment_id}')
async def download_attachment(
    attachment_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    row = await db.get(ScheduleAttachment, attachment_id)
    if row is None:
        raise HTTPException(status_code=404, detail='Attachment not found')
    path = Path(row.file_path)
    if not await asyncio.to_thread(path.is_file):
        raise HTTPException(status_code=404, detail='File not found on disk')
    return serve_file(path, row.file_name, row.file_type)
