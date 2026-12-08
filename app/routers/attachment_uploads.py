"""Presigned task-attachment upload endpoint.

The raw-``PUT`` half of the attachment flow (see
``app/attachment_uploads.py``): an external agent's shell streams a
file to a one-shot signed URL, so the bytes never pass through the
LLM (a model retyping base64 truncates it — measured twice in M7's
live runs).

Auth mirrors the download routes: a signature in the query is judged
on its own merits FIRST; without one the ordinary cookie/bearer flow
runs. Every body is BOUNDED before it can reach disk: the declared
Content-Length is refused unread when it passes the declaration, and
the stream itself is cut the moment it does.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app import attachment_uploads
from app.attachment_uploads import (
    UploadError,
    check_put_request,
    load_record,
)
from app.database import get_db

router = APIRouter(prefix='/api', tags=['attachment-uploads'])


@router.put('/attachment-uploads/{upload_id}')
async def put_attachment(
    upload_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Accept the file bytes as the raw ``PUT`` body.

    ``curl -fsS -X PUT --data-binary @file '<url>'`` is the documented
    shape (multipart is not accepted — the minting tool's curl line
    shows the raw form, and one shape keeps the streaming bound
    simple).
    """
    try:
        await check_put_request(request, db, upload_id)
        record = await load_record(upload_id)
    except UploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)

    # The declaration is part of the signature: refuse a lying
    # Content-Length unread, before a byte reaches disk.
    declared_header = request.headers.get('content-length', '')
    cap = int((record or {}).get('declared_size') or 0)
    if declared_header.isdigit() and int(declared_header) > cap:
        raise HTTPException(
            status_code=413,
            detail=(
                f'Declared Content-Length {declared_header} passes the '
                f"URL's declared size {cap} — mint a new URL with the "
                'true size'
            ),
        )

    async def chunks():
        async for chunk in request.stream():
            yield chunk

    try:
        return await attachment_uploads.stage_stream(upload_id, chunks())
    except UploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
