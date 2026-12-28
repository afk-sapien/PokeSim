"""Checks from outside the app that refuse a request's values, each answered as a Conflict.

The originals raise a plain ValueError, which the manager's handlers answer as an unexpected error, so
every app module must import these checks from here.
"""
from functools import wraps

from .. import cartridges, nicknames, palettes, randomized
from ..runtime import settings
from .errors import Conflict

__all__ = ['unpack', 'validate_generation_settings', 'validate_palette', 'validate_parts', 'validate_play_settings',
           'validate_randomizer', 'validate_speed', 'validate_starter', 'validate_trainer_name']


def refused_as_conflict(check):
    @wraps(check)
    def checked(*args, **kwargs):
        try:
            return check(*args, **kwargs)
        except Conflict:
            raise
        except ValueError as error:
            raise Conflict(str(error)) from error
    return checked


unpack = refused_as_conflict(cartridges.unpack)
validate_generation_settings = refused_as_conflict(cartridges.validate_generation_settings)
validate_starter = refused_as_conflict(cartridges.validate_starter)
validate_parts = refused_as_conflict(nicknames.validate_parts)
validate_trainer_name = refused_as_conflict(nicknames.validate_trainer_name)
validate_palette = refused_as_conflict(palettes.validate_palette)
validate_randomizer = refused_as_conflict(randomized.validate)
validate_play_settings = refused_as_conflict(settings.validate_play_settings)
validate_speed = refused_as_conflict(settings.validate_speed)
