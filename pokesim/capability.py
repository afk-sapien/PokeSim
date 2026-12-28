"""Backend capability errors, which the web layer reports as 501 and never as a busy adventure."""
from pokecore.errors import CoreCapabilityError as CoreBackendCapabilityError


class CoreCapabilityError(CoreBackendCapabilityError):
    """An older Core or PyBoy RS lacks a feature that Gen II requires."""


CAPABILITY_ERRORS = (CoreBackendCapabilityError,)
