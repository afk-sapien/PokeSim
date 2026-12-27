"""The statistics of an adventure: its activity ledgers, shiny log and the stats page."""
from __future__ import annotations

from fastapi import Query

from .. import config
from .journal_art import annotate as species_art


def shiny_names(game):
    if not game.gen2:
        from ..ram import DEX_NAMES
        return DEX_NAMES
    return {entry['dex']: entry['name'] for entry in game.emu.data.species.values() if 1 <= entry.get('dex', 0) <= 251}


def shiny_records(game, shinies):
    """The ledger's counts with the newest shiny log entries and how many of each species there were."""
    from .. import shiny
    generation, names = 2 if game.gen2 else 1, shiny_names(game)
    with game.store.reading() as db:
        return {**shinies, 'log': shiny.log(db, generation, names), 'species': shiny.species(db, generation, names)}


def current_hunt(game):
    """The running hunt, or None while none runs or a trade has the game."""
    from ..progress_events import paged
    from ..statistics import running_hunt

    def hunt_species(dex):
        return shiny_names(game).get(dex)

    def hunt_places(mid):
        """The map's display name for the running hunt, or None for a map without one."""
        if game.gen2:
            return game.emu.data.maps.get(mid, {}).get('name')
        from ..ram import MAP_NAMES
        return MAP_NAMES.get(mid)
    return running_hunt(game.store, hunt_species, hunt_places) if paged(game.emu, game.store) else None


def recent_moments(game, periods):
    """The recent windows, each moment with the species the journal draws for it."""
    for period in periods.values():
        for row in period['moments']:
            species_art(row, game.journal_species)
    return periods


def gen1_statistics(served, since):
    from ..statistics import status, recent, overview, highlights, type_view
    from ..adventure_records import status as record_status
    from ..adventure_counters import status as tallies
    from ..money_flow import status as money_flow
    from ..goal_time import status as goal_time
    from ..catch_rates import status as catch_rates
    from ..legendary_returns import status as returns_status
    from ..battle_power import REFERENCE_TYPES, type_outcomes, type_powers
    from ..pokemon import TYPES
    from ..strategy_data import SPECIES
    emu, store = served.emu, served.store
    current = emu.status()
    collection = (current.get('strategy') or {}).get('collection') or {}
    from ..milestones import apply as milestones
    from ..catches import status as catch_status
    records = milestones(current.get('game') or {}, store)
    goals = records['milestones']
    from .. import step_events, mew_returns
    returns = returns_status(store)
    summary, catches = overview(current, records, returns), catch_status(store)
    shinies = shiny_records(served, records['shiny'])
    return {**status(store), 'overview': summary,
            'milestone_records': record_status(store), 'recent': recent_moments(served, recent(store, since=since)),
            'hunt': current_hunt(served),
            'highlights': highlights(current.get('game')), 'legendary_returns': returns,
            'types': type_view(current.get('game'), type_outcomes, type_powers,
                               lambda: [TYPES[kind] for kind in REFERENCE_TYPES], SPECIES),
            'event_returns': step_events.status(store), 'mew_returns': mew_returns.status(store),
            'collection_records': {'catches': catches,
                                   'rates': catch_rates(store, catches, summary.get('play_clock')),
                                   'perfect_found': goals['perfect_found'],
                                   'perfect_count_is_minimum': goals['perfect_count_is_minimum'],
                                   'shiny': shinies,
                                   # Off means wild grass, cave and water DVs keep the cartridge's limits.
                                   'fair_wild_dvs': getattr(config, 'FAIR_WILD_DVS', False) is True},
            'marathon': collection.get('marathon', {}), 'tallies': tallies(store),
            'money_flow': money_flow(store), 'goal_time': goal_time(store)}


def gen2_statistics(served, since):
    from ..statistics import status, recent, overview, highlights, type_view
    from ..adventure_records import status as record_status
    from ..adventure_counters import status as tallies
    from ..money_flow import status as money_flow
    from ..goal_time import status as goal_time
    from ..catch_rates import status as catch_rates
    from ..gen2.steps import STEPS, status as mew_status
    from ..gen2 import returns as gen2_returns
    from pokecore.gen2.battle_power import battle_power as gen2_power, reference_types, type_outcomes, type_powers
    from ..gen2.tracking import CAPTURES, apply as gen2_goals
    from ..shiny import status as gen2_shiny
    emu, store = served.emu, served.store
    current = emu.status() or {}
    game = current.get('game') or {}
    goals = gen2_goals({'party': game.get('party', []), 'storage': game.get('storage')}, store)['milestones']
    walked = store.get(STEPS) or {}
    shinies = gen2_shiny(store, 2)
    if not shinies['available']:
        # No receipts were kept, so only what is held now is known.
        shinies.update(seen=None, acquired=None)
    held = [mon for mon in game.get('party', []) + (game.get('storage') or {}).get('pokemon', [])
            if not mon.get('egg')]
    shinies['held'] = sum(bool(mon.get('shiny')) for mon in held)
    shinies = shiny_records(served, shinies)
    summary = overview(current, {'milestones': goals}, {
        'steps': walked.get('total'), 'available': bool(walked), 'started_at': walked.get('started_at')})
    catches = store.get(CAPTURES) or {'available': False}
    return {**status(store), 'generation': 2,
            'overview': summary,
            'milestone_records': record_status(store, 2),
            'recent': recent_moments(served, recent(store, since=since, generation=2)),
            'hunt': current_hunt(served),
            'legendary_returns': gen2_returns.status(store), 'event_returns': gen2_returns.event_status(store),
            'highlights': highlights(game, (lambda mon: gen2_power(mon, emu.data),
                                            lambda mon: None if mon.get('egg') else mon.get('dv_total')),
                                     emu.data.species),
            'types': type_view(game, lambda mon: type_outcomes(mon, emu.data),
                               lambda mon: type_powers(mon, emu.data),
                               lambda: [emu.data.type_names.get(kind, str(kind))
                                        for kind in reference_types(emu.data)],
                               emu.data.species),
            'collection_records': {'catches': catches,
                                   'rates': catch_rates(store, catches, summary.get('play_clock')),
                                   'perfect_found': goals['perfect_found'],
                                   'perfect_count_is_minimum': goals['perfect_count_is_minimum'],
                                   'shiny': shinies},
            'mew_returns': mew_status(store), 'tallies': tallies(store),
            'marathon': ((current.get('strategy') or {}).get('collection') or {}).get('marathon', {}),
            'money_flow': money_flow(store), 'goal_time': goal_time(store)}


def install(app, game):
    emu, store, gen2 = game.emu, game.store, game.gen2

    @app.get('/api/statistics/activity')
    def activity_statistics():
        if gen2:
            from ..activity_ledger import gen2_status
            from ..gen2.champion_shop import status as gen2_shop
            return {**gen2_status(emu.data, (emu.status() or {}).get('game'), store),
                    'champion_shop': gen2_shop(store, emu.data)}
        from ..activity_ledger import status
        from ..champion_shop import status as shop_status
        return {**status(store, emu.status().get('game')), 'champion_shop': shop_status(store)}

    @app.get('/api/shiny-log')
    def shiny_log(before: int = Query(ge=1)):
        """Older shiny log entries than the receipt ``before``, a page at a time."""
        from ..shiny import OLDER_PAGE, log
        with store.reading() as db:
            return log(db, 2 if gen2 else 1, shiny_names(game), OLDER_PAGE, before)

    @app.get('/api/statistics')
    def statistics(since: float | None = Query(None, ge=0)):
        """``since`` is the reader's last visit, which their browser keeps, for the recent window ``last``."""
        return (gen2_statistics if gen2 else gen1_statistics)(game, since)
