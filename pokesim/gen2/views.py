"""PokeSim's views of decoded Gen II state: pokecore's fields plus the DV rating and Lv 100 potential."""
from pokecore.gen1_battle_power import dv_rating
from pokecore.gen2.ram import calculated_stats


def rating(mon):
    base = mon.data.species.get(mon.species, {}).get('stats', [0] * 6)
    rated = dv_rating({'dvs': mon.dvs})
    return {'perfect_dvs': sum(mon.dvs) == 75,
            'potential_power': sum(calculated_stats(base, 100, mon.dvs, (65535,) * 5)),
            'dv_total': rated['dv_total'], 'dv_percent': rated['dv_percent'], 'dv_stars': rated['dv_stars']}


def _rated(view, mon):
    """``view`` with the rating placed after ``stat_exp``, so stored and hashed dicts keep their key order."""
    result = {}
    for key, value in view.items():
        result[key] = value
        if key == 'stat_exp':
            result.update(rating(mon))
    return result


def mon_view(mon, egg_view=False):
    """``egg_view`` hides the species of an unhatched egg, as the game does."""
    return _rated(mon.to_dict(egg_view=egg_view), mon)


def state_view(snapshot, egg_view=False):
    view = snapshot.to_dict(egg_view=egg_view)
    if view.get('opponent') is not None:
        # The journal needs the Gen I tables, and this module loads without them.
        from .journal import trainer_name
        view['opponent'] = trainer_name(view['opponent'], view['rival_name'])
    view['party'] = [_rated(entry, mon) for mon, entry in zip(snapshot.party, view['party'])]
    daycare = view['daycare']
    daycare['parents'] = [_rated(entry, mon) if mon else None for mon, entry in zip(snapshot.daycare, daycare['parents'])]
    storage = view['storage']
    storage['pokemon'] = [_rated(entry, mon) for mon, entry in zip(snapshot.stored, storage['pokemon'])]
    return view
