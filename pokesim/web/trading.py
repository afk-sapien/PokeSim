"""One Red, Blue or Yellow adventure's own copies for its Trading page."""
from ..broker import inventory, routine


def unavailable(payload, instance, message):
    inv = inventory.normalise(instance, '', payload)
    return {'connected': False, 'instance': instance, 'version': payload['version'],
            'offers': routine.listings(inv), 'opportunities': [], 'history': [],
            'trading': {'enabled': False}, 'peers': [], 'message': message}
