"""A game says whether its PC would keep an incoming trade, so the coordinator does not send a spare."""
from types import SimpleNamespace

import pytest

from pokesim.pcvalue import Entry, Inputs, rate
from pokesim.runtime.participant import Participant


def participant(stored):
    policy = SimpleNamespace(pc_rated=lambda snapshot, extra=(): rate([*stored, *extra]))
    return SimpleNamespace(emu=SimpleNamespace(policy=policy, snapshot=object()))


def held(position, dex, level, dvs=()):
    return Entry((0, position), (dex, 0), 'Pidgey', level, dvs=dvs)


def test_a_new_species_is_kept_and_a_plain_third_copy_is_not():
    game = participant([held(0, 16, 30, (1, 15, 15, 15, 15)), held(1, 16, 20, (1, 12, 12, 12, 12))])
    assert Participant.would_keep(game, {'dex': 19, 'level': 5})['keep']
    assert not Participant.would_keep(game, {'dex': 16, 'level': 5, 'dvs': [0, 1, 1, 1, 1]})['keep']


def test_a_game_without_a_rating_keeps_everything():
    game = SimpleNamespace(emu=SimpleNamespace(policy=None, snapshot=None))
    assert Participant.would_keep(game, {'dex': 16, 'level': 5})['keep']


@pytest.mark.parametrize('data', [{'dex': 0}, {'dex': 16, 'level': 101}, {'dex': 16, 'dvs': [1, 2]},
                                  {'dex': '16'}, {'dex': 16, 'stat_exp': [-1, 0, 0, 0, 0]},
                                  {'dex': 16, 'gift': 'yes'}])
def test_a_malformed_incoming_pokemon_is_refused(data):
    with pytest.raises(ValueError):
        Participant.would_keep(participant([]), data)


def rated_game(stored, rarity, demand, owned=frozenset({7, 20})):
    """A game whose PC rates with ``demand`` and the generation's ``rarity``, its boxes full, and which
    records the incoming row it was asked about."""
    asked = []

    def pc_rated(snapshot, extra=()):
        asked.extend(extra)
        return rate([*stored, *extra], Inputs(demand=demand, rarity=rarity))

    snapshot = SimpleNamespace(owned=owned, box_counts=(20,) * 12, active_box=0)
    return SimpleNamespace(emu=SimpleNamespace(policy=SimpleNamespace(pc_rated=pc_rated), snapshot=snapshot)), asked


@pytest.mark.parametrize('generation', [1, 2])
def test_a_trade_the_next_visit_would_release_is_refused(generation):
    # The accept check rated an incoming copy as 'traded', 60 points up, while the copy once held is the
    # player's own catch: a cable arrival's trainer joins the partners (trade.partners.add). So the check
    # ranked it first and kept it for the linked adventure that lacks Squirtle, and once held it ranked
    # by its DVs, below the held copy, and the visit the full boxes bring released it.
    from pokesim.investment import dex_rarity
    from pokesim.rarity import generic
    squirtle = Entry((0, 0), (7, 0), 'Squirtle', 10, dvs=(0, 8, 8, 8, 8))
    other = Entry((0, 1), (20, 0), 'Raticate', 10, dvs=(0, 9, 9, 9, 9))
    game, asked = rated_game([squirtle, other], dex_rarity if generation == 1 else generic, {7: 1})
    assert not Participant.would_keep(game, {'dex': 7, 'level': 10, 'dvs': [0, 2, 2, 2, 2]})['keep']
    assert [row.origin for row in asked] == ['caught']


@pytest.mark.parametrize('data, origin', [({'dex': 7}, 'caught'), ({'dex': 7, 'gift': False}, 'caught'),
                                          ({'dex': 7, 'gift': True}, 'gift'), ({'dex': 144}, 'legendary'),
                                          ({'dex': 243}, 'legendary'), ({'dex': 243, 'gift': True}, 'legendary')])
def test_an_incoming_copy_is_rated_with_the_origin_it_carries_once_held(data, origin):
    # The coordinator marks a gift a Gen II recipient will hold as one (Coordinator._offer_for). A
    # payload from before the mark, without the field, is not a gift.
    from pokesim.rarity import generic
    game, asked = rated_game([], generic, {})
    Participant.would_keep(game, {'level': 10, **data})
    assert [row.origin for row in asked] == [origin]


# Gen II rates each Unown letter as its own group (pcvalue.group). DVs (15, 9, 9, 9, 9) and (0, 1, 1, 1, 1)
# both give A, and (3, 2, 2, 2, 2) gives I.
HELD_UNOWN = [Entry((0, 0), (201, 1), 'Unown', 10, dvs=(15, 9, 9, 9, 9)),
              Entry((0, 1), (201, 9), 'Unown', 10, dvs=(3, 2, 2, 2, 2))]


def test_an_incoming_unown_is_rated_among_the_held_copies_of_its_letter():
    # Built as (201, 0), an incoming Unown matched no held letter, so it was the "Only copy" of its own
    # group and every Unown offered was accepted, then released at the next visit as a spare A.
    from pokesim.rarity import generic
    game, asked = rated_game(HELD_UNOWN, generic, {}, owned=frozenset({201}))
    assert not Participant.would_keep(game, {'dex': 201, 'level': 10, 'dvs': [0, 1, 1, 1, 1]})['keep']
    assert [row.group for row in asked] == [(201, 1)]


def test_an_incoming_unown_without_dvs_has_no_letter_and_is_refused():
    # The coordinator sends each offer's DVs, and every Gen II row carries them. An ask without them names
    # no letter, so the copy is refused as any copy whose DVs are unknown, not kept as an "Only copy".
    from pokesim.pcvalue import verdict
    from pokesim.rarity import generic
    game, asked = rated_game(HELD_UNOWN, generic, {}, owned=frozenset({201}))
    assert not Participant.would_keep(game, {'dex': 201, 'level': 10})['keep']
    assert verdict(rate([*HELD_UNOWN, *asked], Inputs(rarity=generic))).reason == 'DVs not known'


def test_gen1_rates_an_extra_row_after_the_pc(monkeypatch):
    from pokesim.policies import team
    monkeypatch.setattr(team, 'entries', lambda *args: [held(0, 16, 30, (1, 15, 15, 15, 15))])
    extra = held(-1, 16, 5)
    rows = team.release_rated(object(), extra=(extra,))
    assert [row.entry for row in rows] == [held(0, 16, 30, (1, 15, 15, 15, 15)), extra]
    assert rows[-1].status == 'spare'
