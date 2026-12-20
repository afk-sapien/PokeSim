"""A ready in-game trade with no copy it may give asks for a catch of the species it wants. The draw offers
that catch as a partner hunt, never a comeback that waits for a League lap, and the battle keeps the first
copy it meets, so the trade is taken. A Red save with every fighter at level 100 and a full purse once drew
nothing for 13 minutes beside three ready trades, since a lap was not offered and each catch it needed was a
spent DV hunt, which runs only in a lap's turn.
"""
import random
from dataclasses import replace
from unittest.mock import Mock

from pokesim.investment import SEARCH_BUDGET
from pokesim.planning.arbiter import Tier
from pokesim.policies.collection import BELOW_LAP, PARTNER_WAITS, Collection, picker_group
from pokesim.policies.navigation import Navigator
from pokesim.policies.storage import StorageController
from pokesim.ram import StoredMon
from pokesim.strategy_data import ITEMS, MAPS, WORLD
from test_collection import sid, state
from test_strategy import mon

# The Route 2 trade house's return: it gives its species for a copy of ASKED.
ASKED, GIVEN = 63, 122
READY = {'trade_1': {'dex': GIVEN, 'room': MAPS['ROUTE_2_TRADE_HOUSE'], 'item': None}}
PLAIN = (15, 1, 3, 5, 7)


def fighter(number, level=100, dvs=PLAIN):
    return mon(species=sid(number), level=level, trainer_id=1, dvs=dvs, hp=300, max_hp=300)


def postgame(party):
    return state(map=MAPS['ROUTE_1'], money=999999, hall_of_fame_count=1, owned=frozenset(range(1, 152)),
                 items=tuple((ITEMS[item], 10) for item in ('POKE_BALL', 'OLD_ROD', 'GOOD_ROD', 'SUPER_ROD')),
                 party=party, box_counts=(0,) * 12)


def collection(snapshot, searches, credits=()):
    c = Collection()
    c.completed_champion = True
    c.returned_events = dict(READY)
    c.quality_searches = {str(member.species): searches for member in snapshot.party}
    c.observe(snapshot)
    if credits:
        c.milestones = {'level_100': set(credits)}
    return c


def draw(snapshot, searches, credits=()):
    """The offers draw of ``snapshot`` with a ready trade, every held species searched ``searches`` times
    and the level 100 credits ``credits`` held, as options, projects and the projects left out."""
    c = collection(snapshot, searches, credits)
    nav = Navigator()
    nav.visits = {(m, 0, 0): 1 for m in WORLD}
    nav.distance_lookup = Mock(return_value=lambda targets: 10 if targets else None)
    skipped = {}
    options, projects, _, _ = c.offers(snapshot, nav, random.Random(0), skipped)
    return c, options, projects, skipped


# Six fighters at level 100. The one copy of the asked species is one of them, too strong to give.
SPENT = postgame(tuple(fighter(number) for number in (ASKED, 9, 6, 3, 68, 65)))


def partner_catches(options, projects):
    return [projects[option.key] for option in options
            if projects[option.key].get('species') == sid(ASKED) and projects[option.key]['method'] != 'trade']


def test_a_ready_trade_with_no_copy_to_give_draws_a_needed_catch_of_the_asked_species():
    _, options, projects, skipped = draw(SPENT, SEARCH_BUDGET)
    catches = partner_catches(options, projects)
    assert catches, 'the draw left the ready trade with no way to a partner'
    # A hunt for the trade's give, never a comeback, and the first copy met will do.
    assert all(project['partner'] and not project.get('comeback') and project['hunt_chance'] == 1
               for project in catches)
    assert all(picker_group(project, '', SPENT.owned)[1].endswith('(partner needed)') for project in catches)
    # No catch of the asked species is left out for want of a lap.
    assert not [key for key, (project, why, _) in skipped.items()
                if project.get('species') == sid(ASKED) and why == BELOW_LAP]


def test_a_partner_catch_waits_while_the_draw_offers_training():
    # Training whose level 100 credit is held is filler, the partner hunt's tier, and the hunt's value beat
    # it there: a deep Red rung hunted a partner where it had trained, and its waste rose 3.7 points.
    snapshot = postgame(SPENT.party[:5] + (fighter(130, level=60, dvs=(14, 2, 4, 6, 8)),))
    _, options, projects, skipped = draw(snapshot, SEARCH_BUDGET, credits=range(1, 152))
    assert any(projects[option.key]['method'] == 'train' and option.tier == Tier.FILLER for option in options)
    assert not [project for project in partner_catches(options, projects) if project.get('partner')]
    waiting = [why for key, (project, why, _) in skipped.items() if project.get('partner')]
    assert waiting and set(waiting) == {PARTNER_WAITS}


def test_the_battle_keeps_the_plainest_copy_a_partner_catch_meets():
    _, options, projects, _ = draw(SPENT, SEARCH_BUDGET)
    c = collection(SPENT, SEARCH_BUDGET)
    c.project = partner_catches(options, projects)[0]
    battle = replace(SPENT, in_battle=1, battle_type=0)
    assert c.repeat_target(sid(ASKED), c.project['map'], battle, (0, 0, 0, 0, 0)) == sid(ASKED)
    # Outside a partner catch the same copy is no better than the one held, so it is left.
    c.project = dict(c.project, partner=False, needed_capture=False, dv_hunt=True)
    assert c.repeat_target(sid(ASKED), c.project['map'], battle, (0, 0, 0, 0, 0)) is None


def boxed(position, dvs):
    return StoredMon(1, position, sid(16), 30, '', (33,), 8000, dvs, (0,) * 5, trainer_id=1)


# Every box full. The only copies that may go are spares rarer than any plain copy a battle meets, so a
# better-copy catch's PC visit would release a rarer copy than it brings.
SPARES = (boxed(0, (15, 15, 15, 15, 15)), boxed(1, (15, 15, 15, 14, 15)), boxed(2, (15, 15, 14, 15, 15)))
FULL = replace(SPENT, box_counts=(20,) * 12, stored_details=SPARES,
               stored_pokemon=tuple((p.box, p.species, p.level, p.nick) for p in SPARES))


def test_with_every_box_full_the_partner_catch_opens_and_its_battle_keeps_the_plainest_copy():
    # The give is handed over at once, so the release its visit adds pays for what the trade brings.
    # The Red stall save's PC was full, and a test of the worst wild copy refused every partner catch.
    _, options, projects, skipped = draw(FULL, SEARCH_BUDGET)
    catches = [project for project in partner_catches(options, projects) if project.get('partner')]
    assert catches and all(project['hunt_chance'] == 1 for project in catches)
    c = collection(FULL, SEARCH_BUDGET)
    c.project = catches[0]
    battle = replace(FULL, in_battle=1, battle_type=0)
    assert c.repeat_target(sid(ASKED), c.project['map'], battle, (0, 0, 0, 0, 0)) == sid(ASKED)
    c.project = dict(c.project, partner=False)
    assert c.repeat_target(sid(ASKED), c.project['map'], battle, (0, 0, 0, 0, 0)) is None


def test_a_full_pc_keeps_the_copy_a_ready_trade_will_give_until_the_trade_is_taken():
    # A Red replay caught its partner, the next room-making release let that plain copy go, and the draw
    # asked for the same catch again: catch, release, catch.
    partner = StoredMon(1, 0, sid(ASKED), 5, '', (33,), 135, (2, 3, 4, 5, 6), (0,) * 5, trainer_id=1)
    snapshot = replace(FULL, stored_details=(partner,), stored_pokemon=((1, sid(ASKED), 5, ''),))
    c = collection(snapshot, SEARCH_BUDGET)
    trade = next(row for rows in c.sources().values() for row in rows
                 if row['method'] == 'trade' and row['give'] == sid(ASKED))
    assert c.trade_candidate(snapshot, trade)['position'] == 0
    for project in ({}, dict(trade, species=sid(GIVEN))):
        # The plain copy is the PC's only spare by rank, yet it is the trade's give, so nothing may go.
        assert StorageController.release_target(snapshot, project, {}, c) is None
        row = next(row for row in StorageController.rated(snapshot, project, {}, c) if row.entry.slot == (1, 0))
        assert row.status == 'floor' and 'Plan role' in dict(row.parts)


def test_once_a_copy_may_go_the_draw_takes_the_trade_and_no_longer_asks_for_a_catch():
    caught = fighter(ASKED, level=5, dvs=(2, 3, 4, 5, 6))
    snapshot = postgame(SPENT.party[:5] + (caught,))
    _, options, projects, _ = draw(snapshot, SEARCH_BUDGET)
    assert any(projects[option.key].get('event_return') == 'trade_1' for option in options)
    assert not [project for project in partner_catches(options, projects) if project.get('partner')]
