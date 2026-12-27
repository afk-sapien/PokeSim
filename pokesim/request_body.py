"""Reading a request's body, for the Library and for an adventure's own server."""
import asyncio
import json

from fastapi import HTTPException

# A JSON body must arrive whole within this many seconds.
BODY_SECONDS = 30


async def after_body(request):
    """Check the rights again once a body is in, as `json_body` does, for routes that stream it."""
    recheck = getattr(request.state, 'recheck', None)
    if recheck is not None:
        await recheck(request)


async def json_body(request, limit=65536):
    """The request's JSON object, read within BODY_SECONDS.

    The access check ran before the body arrived, so the rights are checked again once it has, and
    ``request.state.actor`` becomes the actor read now.
    """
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
