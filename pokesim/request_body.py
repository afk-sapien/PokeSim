import asyncio
import json

from fastapi import HTTPException

BODY_SECONDS = 30


async def after_body(request):
    """Check the rights again once a body is in: they may have changed while it arrived."""
    recheck = getattr(request.state, 'recheck', None)
    if recheck is not None:
        await recheck(request)


async def json_body(request, limit=65536):
    raw = bytearray()
    try:
        async with asyncio.timeout(BODY_SECONDS):
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw) > limit:
                    raise HTTPException(413, 'Request is too large')
    except TimeoutError as error:
        raise HTTPException(408, 'The request body took too long') from error
    await after_body(request)
    try:
        value = json.loads(raw or b'{}')
    except ValueError as error:
        raise HTTPException(400, 'Invalid JSON') from error
    if not isinstance(value, dict):
        raise HTTPException(400, 'Expected an object')
    return value
