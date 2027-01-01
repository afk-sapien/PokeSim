"""A Generation I PC is rated again only for the species that changed since the last rating, and the answer stays the
one a fresh rating gives."""
from dataclasses import replace

from pokesim import pcvalue
from pokesim.policies import team
from pokesim.policies.strategic import StrategicPolicy
from pokesim.ram import StoredMon
from test_trade_partner_catch import fighter, postgame, sid, stored

RARE, COMMON = (9, 9, 9, 9, 9), (4, 4, 4, 4, 4)


def view(*boxed, party=(9, 6, 3), experience=0):
    rows = tuple(StoredMon(1, i, sid(number), level, '', (33,), level ** 3, dvs, (0,) * 5, trainer_id=1)
                 for i, (number, level, dvs) in enumerate(boxed))
    first, *others = map(fighter, party)
    return replace(postgame((replace(first, experience=experience), *others)), stored_details=rows, stored_pokemon=stored(*rows),
                   box_counts=(0, len(rows)) + (0,) * 10)


def test_a_battle_has_only_the_species_it_changed_rated_again(monkeypatch):
    policy, rated, plain = StrategicPolicy(7), [], pcvalue._rate
    monkeypatch.setattr(pcvalue, '_rate', lambda entries, *args: rated.append({entry.dex for entry in entries}) or plain(entries, *args))
    boxed = (16, 20, COMMON), (16, 30, RARE), (63, 9, COMMON)
    for snapshot, again in ((view(*boxed), {9, 6, 3, 16, 63}), (view(*boxed), set()), (view(*boxed, experience=50), {9}),
                            (view(*boxed, (63, 12, RARE), experience=50), {63})):
        policy.pc_rated(snapshot)
        assert rated == [again] * bool(again)
        rated.clear()


def test_a_release_is_picked_from_the_rating_that_is_there(monkeypatch):
    policy, rated, plain = StrategicPolicy(7), [], pcvalue._rate
    monkeypatch.setattr(pcvalue, '_rate', lambda entries, *args: rated.append({entry.dex for entry in entries}) or plain(entries, *args))
    monkeypatch.setattr(team, '_RELEASE', [None] * 4)
    boxed = (63, 9, COMMON), (16, 30, RARE), (16, 20, COMMON)
    policy.pc_rated(view(*boxed, (16, 10, COMMON)))
    target = policy.release_choice(view(*boxed), frozenset(), {})
    assert rated[1:] == [{16}]
    # Another slot to avoid, so the answer is not the kept one, but the rating under it is.
    assert target == policy.release_choice(view(*boxed), frozenset({(9, 9)}), {})
    assert not rated[2:]
    monkeypatch.setattr(team, '_RELEASE', [None] * 4)
    assert target == StrategicPolicy(7).release_choice(view(*boxed), frozenset(), {})
    assert rated[2] == {3, 6, 9, 16, 63}


def test_the_copies_behind_a_release_move_up_a_slot_and_are_not_rated_again(monkeypatch):
    policy, rated, plain = StrategicPolicy(7), [], pcvalue._rate
    policy.pc_rated(view((20, 9, COMMON), (16, 20, COMMON), (16, 30, RARE), (63, 9, COMMON)))
    monkeypatch.setattr(pcvalue, '_rate', lambda entries, *args: rated.append({entry.dex for entry in entries}) or plain(entries, *args))
    after = view((16, 20, COMMON), (16, 30, RARE), (63, 9, COMMON))
    kept = policy.pc_rated(after)
    assert not rated and [row.entry.slot for row in kept if row.entry.slot] == [(1, 0), (1, 1), (1, 2)]
    assert list(kept) == list(StrategicPolicy(7).pc_rated(after))
    assert [row.entry.record for row in kept] == [row.entry.record for row in StrategicPolicy(7).pc_rated(after)]


def test_a_rating_built_on_the_last_one_equals_a_fresh_one():
    policy = StrategicPolicy(7)
    views = [view((16, 20, COMMON)), view((16, 20, COMMON), (16, 30, RARE)), view((16, 30, RARE), (16, 20, COMMON)),
             view((16, 20, COMMON), (17, 30, RARE)), view((16, 20, COMMON), (17, 30, RARE), party=(9, 6, 16)), view()]
    for snapshot in (*views, *reversed(views)):
        kept = policy.pc_rated(snapshot)
        policy.last_rated = None
        assert list(kept) == list(policy.pc_rated(snapshot))
        policy.last_rated = kept
