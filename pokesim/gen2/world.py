"""Persistent map changes derived from cartridge event flags."""
from pokecore.gen2.maps import event_changes


def update(regions, snapshot):
    """Show every map's flag-dependent walls and doors to ``regions``, skipped while nothing they depend on
    changed."""
    if regions.drawn_from == (snapshot.map, snapshot.event_flags, regions.changes):
        return
    for mid, grid in event_changes(snapshot.data, snapshot, regions.live).items():
        regions.observe(mid, grid)
    regions.drawn_from = snapshot.map, snapshot.event_flags, regions.changes
