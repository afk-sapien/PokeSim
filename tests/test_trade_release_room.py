"""A trade never fails for a full PC while a spare duplicate can be released to make room."""
from types import SimpleNamespace

import pytest

from pokesim.gen2 import trading
from pokesim.gen2.menus import ChangeBox, Release
from pokesim.gen2.preparation import FULL, Preparation
from pokesim.gen2.release import spares
from pokesim.runtime.participant import keeps
from pokesim.trade.preferences import identity

SNORLAX, SNEASEL = 143, 215


def mon(species, *, box=0, position=0, dvs=(8, 8, 8, 8, 8), trainer_id=4321, **extra):
    fields = dict(species=species, egg=False, box=box, position=position, trainer_id=trainer_id, dvs=dvs, level=50,
                  held_item=0, experience=8000, stat_exp=(0,) * 5, nick='SNORLAX', moves=(33, 0, 0, 0))
    fields.update(extra)
    return SimpleNamespace(**fields)


def full(stored, party=None, active_box=0):
    party = party if party is not None else tuple(mon(9, box=None, position=None, trainer_id=slot, nick='TOTODILE')
                                                   for slot in range(6))
    return SimpleNamespace(party=tuple(party), stored=tuple(stored), active_box=active_box, box_counts=(20,) * 14,
                           frame=100, pockets={'items': ()}, money=0)


def gold_like():
    """Eggs, which the cartridge refuses to release, single copies and boxed Snorlax holding Leftovers."""
    # Even DVs leave the HP DV at 0, so a higher DV total is a rarer copy.
    lead = mon(SNORLAX, box=None, position=None, held_item=146, dvs=(0, 12, 12, 12, 12))
    boxed = [mon(SNORLAX, box=box, position=position, held_item=146, dvs=dvs)
             for box, position, dvs in ((4, 3, (0, 8, 8, 8, 8)), (11, 1, (0, 4, 6, 8, 6)), (13, 5, (0, 14, 12, 12, 12)))]
    eggs = [mon(SNEASEL, box=0, position=position, egg=True, level=5) for position in range(3)]
    single = mon(1, box=2, position=0)
    return full([*eggs, single, *boxed], party=[lead, *(mon(9, box=None, position=None, trainer_id=slot) for slot in range(5))])


def test_a_trade_may_release_a_spare_holding_an_item_but_never_an_egg_or_a_last_copy():
    snapshot = gold_like()
    # The weakest boxed Snorlax goes first. The lead and best copies, the eggs and the single Bulbasaur stay.
    assert [(m.box, m.position) for m in spares(snapshot)] == [(11, 1), (4, 3)]
    plain = mon(SNORLAX, box=6, position=0, dvs=(0, 10, 10, 8, 8))
    trained = mon(SNORLAX, box=6, position=1, dvs=(0, 2, 2, 2, 2), stat_exp=(30000,) * 5)
    roomy = full([*snapshot.stored, plain, trained], party=snapshot.party)
    # The rarest copy covers the rest, the trained one too, and they go commonest first.
    assert [(m.box, m.position) for m in spares(roomy)] == [(6, 1), (11, 1), (4, 3), (6, 0)]


def test_a_shiny_and_the_rarest_copy_stay_while_a_plain_one_goes():
    best = mon(SNORLAX, box=1, position=0, dvs=(13, 13, 13, 13, 13))
    shiny = mon(SNORLAX, box=1, position=1, dvs=(1, 10, 10, 10, 10), held_item=146)
    perfect = mon(SNORLAX, box=1, position=2, dvs=(15, 15, 15, 15, 15), held_item=146)
    egg = mon(SNORLAX, box=1, position=3, egg=True, level=5)
    # The shiny scores highest, so it is the best copy, and the perfect one is the rarest copy.
    assert spares(full([best, shiny, perfect, egg])) == [best]
    assert spares(full([shiny, perfect, egg])) == []


def test_trade_spare_protects_keep_hand_picked_and_wished_pokemon(real_data, monkeypatch):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='chikorita')
    snapshot = gold_like()
    weakest, middle, best = sorted(snapshot.stored[4:], key=lambda m: sum(m.dvs))
    # With six in the party and every box full the Leftovers can never come off, so the spares go with them.
    # A refill takes both spares in one visit, box by box, so it starts in box 4. A trade gives up the weakest.
    assert policy.release_target(snapshot) is middle
    assert policy.trade_spare(snapshot) is weakest
    key = lambda m: identity({'trainer_id': m.trainer_id, 'dvs': m.dvs, 'dex': m.species})  # noqa: E731
    # A Pokémon set to Never trade and one hand-picked for a trade (even by an older trainer-and-DV key) stay.
    policy.trade_preferences = lambda: {key(weakest): {'state': 'locked'}}
    assert policy.trade_spare(snapshot) is middle
    # With the weaker spares protected, the boxed upgrade stays even though the party has a copy.
    assert policy.trade_spare(snapshot, protect=[key(middle).split('-')[0]]) is None
    assert policy.trade_spare(snapshot, protect=[key(middle), key(best)]) is None
    # No wild one brings a Snorlax back, and a wished one may leave, so none is sure to stay and no third copy goes.
    assert policy.trade_spare(snapshot, wished=[SNORLAX]) is None
    monkeypatch.setattr('pokesim.gen2.release.hard', lambda data: {})
    policy = Policy(real_data, seed=1, starter='chikorita')
    policy.trade_preferences = lambda: {key(weakest): {'state': 'locked'}}
    assert policy.trade_spare(snapshot, wished=[SNORLAX]) is middle


def test_a_full_game_offers_only_what_leaves_it_a_spare_to_let_go(real_data, monkeypatch):
    from pokesim.gen2.policy import Policy
    monkeypatch.setattr(trading, 'available_trade_item', lambda *args, **kwargs: 0)
    monkeypatch.setattr(trading, 'compatible', lambda *args: True)
    policy = Policy(real_data, seed=1, starter='chikorita')
    policy.in_league = lambda snapshot: False
    snapshot = gold_like()
    snapshot.items = ()
    weakest, middle, _ = sorted(snapshot.stored[4:], key=lambda m: sum(m.dvs))
    key = lambda m: identity({'trainer_id': m.trainer_id, 'dvs': m.dvs, 'dex': m.species})  # noqa: E731
    row = lambda m: {**vars(m), 'box': (m.box or 0) + 1, 'position': (m.position or 0) + 1, 'dex': m.species,  # noqa: E731
                     'trade_key': key(m), 'trade_preference': 'locked' if key(m) in locked else 'auto'}
    emu = SimpleNamespace(snapshot=snapshot, policy=policy, data=real_data, store=None)

    def offered():
        policy.trade_preferences = lambda: {name: {'state': 'locked'} for name in locked}
        return {mon['trade_key'] for mon in trading.offers(emu, {'party': [], 'storage': {'pokemon': [
            row(m) for m in snapshot.stored]}})}

    def prepares(name):
        try:
            return bool(Preparation(emu, {'protect': [name]}).make_room(snapshot))
        except ValueError:
            return False

    locked = {key(weakest)}
    # The middle Snorlax is the one spare that may go, and its own preparation keeps it.
    assert key(middle) not in offered() and not prepares(key(middle))
    locked = set()
    assert {key(weakest), key(middle)} <= offered() and all(map(prepares, offered()))
    # With a free slot nothing has to go.
    locked, snapshot.box_counts = {key(weakest)}, (19,) + (20,) * 13
    assert key(middle) in offered()


def test_a_refused_spare_stays_refused_where_it_moves_and_its_old_row_stays_open(real_data):
    """A release moves every later row up by one, so a refusal tied to the row would hit the wrong Pokémon."""
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='chikorita')
    snapshot = gold_like()
    weakest, middle, _ = sorted(snapshot.stored[4:], key=lambda m: sum(m.dvs))
    prep = Preparation(SimpleNamespace(policy=policy), {})
    assert prep.make_room(snapshot) == ChangeBox(weakest.box)
    prep.refused.append([weakest.species, weakest.trainer_id, list(weakest.dvs)])
    assert prep.make_room(snapshot) == ChangeBox(middle.box)
    middle.box, middle.position, weakest.position = weakest.box, weakest.position, weakest.position - 1
    snapshot.active_box = middle.box
    assert prep.make_room(snapshot) == Release(middle.box, middle.position,
                                               [middle.species, middle.trainer_id, list(middle.dvs)])
    # The refusal belongs to this preparation alone.
    assert policy.trade_spare(snapshot) is weakest


def preparation(spare=None, boxes=(20,) * 14):
    events, saved = [], {}
    policy = SimpleNamespace(trade_spare=lambda snapshot, protect, wished, refused: spare)
    emu = SimpleNamespace(policy=policy, data=SimpleNamespace(species={SNORLAX: {'name': 'Snorlax'}}),
                          store=SimpleNamespace(set=saved.__setitem__),
                          _event=lambda event, snapshot: events.append(event))
    state = {'id': 't', 'trade_key': 'k', 'protect': ['k'], 'wished': []}
    return Preparation(emu, state), events, saved


def test_preparation_lets_go_only_a_spare_the_release_rule_allows(monkeypatch):
    # The Link prep runner presses its Release outside Policy.menu_step, so it asks the rule itself.
    spare = mon(SNORLAX, box=11, position=1, dvs=(5, 6, 7, 8, 6), level=50, nick='ZZZ')
    asked = []
    monkeypatch.setattr('pokesim.gen2.release.may_release',
                        lambda policy, snapshot, box, position: asked.append((box, position)))
    prep, _, _ = preparation(spare)
    with pytest.raises(ValueError, match=FULL):
        prep.make_room(full([spare], active_box=11))
    assert asked == [(11, 1)]


def test_preparation_releases_one_safe_spare_when_every_box_is_full(monkeypatch):
    monkeypatch.setattr('pokesim.gen2.release.may_release', lambda *args: True)
    spare = mon(SNORLAX, box=11, position=1, dvs=(5, 6, 7, 8, 6), level=50, nick='ZZZ')
    snapshot = full([spare], active_box=3)
    prep, events, saved = preparation(spare)
    prep.emu._pc_value_text = lambda snapshot, mon: f'It was Lv {mon.level} and one at Lv 60 stays'
    assert prep.make_room(snapshot) == ChangeBox(11)
    snapshot.active_box = 11
    menu = prep.make_room(snapshot)
    assert menu == Release(11, 1, [SNORLAX, 4321, [5, 6, 7, 8, 6]])
    prep.announce(snapshot)
    assert events == [] and prep.released is None
    prep.released = spare
    snapshot.stored = ()
    prep.announce(snapshot)
    assert [event.title for event in events] == ['Released ZZZ (Snorlax Lv 50) to make room for a trade']
    assert events[0].body.endswith('for a trade. PC value: It was Lv 50 and one at Lv 60 stays.')
    assert saved['interaction_preparation']['released'][0]['species'] == SNORLAX


def test_preparation_with_nothing_safe_to_release_fails_with_a_clear_error():
    prep, _, _ = preparation(None)
    with pytest.raises(ValueError, match='Every PC box is full and no spare duplicate can be safely released'):
        prep.make_room(full([]))
    assert 'Every PC box is full' in FULL
    prep, _, _ = preparation(None)
    roomy = full([])
    roomy.box_counts = (20, 20, 7) + (20,) * 11
    assert prep.make_room(roomy) == ChangeBox(2)


def test_a_full_pc_with_a_safe_spare_still_offers_and_lists_its_boxed_pokemon():
    snapshot = full([mon(SNORLAX)])
    assert trading.sealed(snapshot)
    assert trading.sealed(snapshot, SimpleNamespace(trade_spare=lambda snapshot: None))
    assert not trading.sealed(snapshot, SimpleNamespace(trade_spare=lambda snapshot: mon(SNORLAX)))
    snapshot.party = snapshot.party[:5]
    assert not trading.sealed(snapshot, SimpleNamespace(trade_spare=lambda snapshot: None))


def test_prepare_requests_carry_only_well_formed_keeps():
    assert keeps({}) == {'protect': [], 'wished': []}
    assert keeps({'protect': ['abc', 7, ''], 'wished': [143, 0, 252, '1', True]}) == {'protect': ['abc'], 'wished': [143]}
