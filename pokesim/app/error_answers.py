"""What the Library answers when a request fails with one of its error types, or with none of them."""
import logging

from fastapi.responses import JSONResponse, Response
from starlette.requests import ClientDisconnect

from ..capability import CoreBackendCapabilityError
from .errors import CapReached, Conflict, Damaged, NotFound, Refused
from .offers import Changed, LimitReached, NoLongerManaged, OwnerOnly
from .ownership import NoLongerOwner
from .trade_builder import ViewOnlyError

log = logging.getLogger(__name__)
# The answer to a request that failed with an error no app type describes.
UNEXPECTED = 'PokeSim hit an unexpected error. The log has the details.'


def install(app):
    @app.exception_handler(NotFound)
    async def not_found(request, error):
        return JSONResponse({'detail': str(error)}, status_code=404)

    @app.exception_handler(Conflict)
    @app.exception_handler(Refused)
    async def conflict(request, error):
        return JSONResponse({'detail': str(error)}, status_code=409)

    @app.exception_handler(Damaged)
    async def damaged(request, error):
        return JSONResponse({'detail': str(error)}, status_code=400)

    @app.exception_handler(ValueError)
    @app.exception_handler(KeyError)
    @app.exception_handler(RuntimeError)
    async def untyped(request, error):
        """A builtin error with no app type is a bug, so it is logged with its traceback and answered 500.

        The answer leaves the message out, since it was never written for the person who asked.
        The watchdog picks up the error record and alerts like any other unexpected error.
        """
        log.error('%s %s failed with a %s that has no app error type', request.method, request.url.path,
                  type(error).__name__, exc_info=error)
        return JSONResponse({'detail': UNEXPECTED}, status_code=500)

    @app.exception_handler(CoreBackendCapabilityError)
    async def unsupported(request, error):
        return JSONResponse({'detail': str(error)}, status_code=501)

    @app.exception_handler(ViewOnlyError)
    async def view_only(request, error):
        return JSONResponse({'detail': str(error)}, status_code=403)

    @app.exception_handler(NoLongerOwner)
    @app.exception_handler(NoLongerManaged)
    @app.exception_handler(OwnerOnly)
    async def owner_only(request, error):
        return JSONResponse({'detail': str(error)}, status_code=403)

    @app.exception_handler(LimitReached)
    async def too_many_offers(request, error):
        return JSONResponse({'detail': str(error)}, status_code=429)

    @app.exception_handler(Changed)
    async def offer_changed(request, error):
        return JSONResponse({'detail': str(error), 'changed': True, 'offer': error.offer}, status_code=409)

    @app.exception_handler(CapReached)
    async def cap_reached(request, error):
        return JSONResponse({'detail': str(error), 'cap': True}, status_code=409)

    # A browser that leaves while sending a body has gone, so there is no one to tell.
    @app.exception_handler(ClientDisconnect)
    async def departed(request, error):
        return Response(status_code=499)
