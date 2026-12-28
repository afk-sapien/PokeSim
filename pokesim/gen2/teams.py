"""Temporarily assemble an activity team through the cartridge PC.

Pokémon are matched by trainer ID, DVs and evolution family. Bred siblings often share all three, so every match
must count copies and not test membership.
"""
from collections import Counter
from dataclasses import replace

from pokecore.identity import family_key, is_legacy, legacy

from .menus import ChangeBox, Release, Storage
from .standdown import exhausted, forget, pc_key, stand_down, standing_down, team_key

# Consecutive PC visits with nothing left to do before an assembly stands down.
BLOCKED_LIMIT = 8


def key(mon):
    """The trade key ``identity`` gives for the view of ``mon``, without building that slow view. An egg's key
    holds the species it hatches as, which its egg view hides."""
    return family_key(mon.trainer_id, mon.dvs, mon.species)


def keys(mons, wanted):
    """The keys of ``mons`` in the form ``wanted`` holds. Older saves hold trainer and DV signatures without the
    family."""
    if any(is_legacy(value) for value in wanted):
        return [legacy(key(mon)) for mon in mons]
    return [key(mon) for mon in mons]


def assembled(snapshot, wanted):
    return Counter(keys(snapshot.party, wanted)) == Counter(wanted)


def reachable(snapshot, wanted):
    """Whether every wanted copy is in the party or the PC."""
    return not Counter(wanted) - Counter(keys([*snapshot.party, *snapshot.stored], wanted))


def no_room(policy, snapshot, wanted):
    """Whether the team cannot be assembled until box slots free up.

    A full party must deposit before it can withdraw, so it needs one free slot even when the swaps would even
    out.
    """
    need = Counter(wanted)
    deposits = 0
    for value in keys(snapshot.party, wanted):
        if need[value] > 0:
            need[value] -= 1
        else:
            deposits += 1
    if not deposits:
        return False
    withdrawals = sum((need & Counter(keys(snapshot.stored, wanted))).values())
    slots = deposits - withdrawals
    if withdrawals and len(snapshot.party) >= 6:
        slots = max(slots, 1)
    free = sum(max(0, 20 - count) for count in snapshot.box_counts)
    return slots > free and policy.release_target(snapshot) is None


def changes(snapshot, wanted):
    """(last party slot to deposit, first stored Pokémon to withdraw). Either may be None."""
    need = Counter(wanted)
    extra = None
    for slot, value in enumerate(keys(snapshot.party, wanted)):
        if need[value] > 0:
            need[value] -= 1
        else:
            extra = slot
    missing = next((mon for mon, value in zip(snapshot.stored, keys(snapshot.stored, wanted)) if need[value] > 0), None)
    return extra, missing


def assemble(policy, snapshot, wanted, Goal, label, trip=None):
    """A goal at a PC until the party is the wanted team, then None. ``trip`` is the trip the team is for, if any
    (policy/state.py Goal.trip).

    None also means the team stood down, so callers that must know check ``assembled``.
    """
    wanted = list(wanted)
    collection = policy.collection
    if assembled(snapshot, wanted):
        collection.pop('activity_team', None)
        forget(policy, pc_key(wanted))
        return None
    if standing_down(policy, team_key(wanted)):
        if collection.get('activity_team') == wanted:
            collection.pop('activity_team')
        return None
    if not reachable(snapshot, wanted):
        collection.pop('activity_team', None)
        forget(policy, pc_key(wanted))
        stand_down(policy, team_key(wanted))
        return None
    previous = collection.get('activity_team')
    if previous is not None and previous != wanted:
        forget(policy, pc_key(previous))
    collection['activity_team'] = wanted
    goal = policy.storage_goal(snapshot)
    return replace(goal, key='collection_activity_team', label=label, trip=trip)


def arrive(policy, snapshot):
    if policy.goal.key != 'collection_activity_team':
        return None
    extra, missing = changes(snapshot, policy.collection['activity_team'])
    # Withdrawing first frees a box slot for the deposits that follow.
    if missing is not None and len(snapshot.party) < 6:
        policy.menu = (ChangeBox(missing.box) if snapshot.active_box != missing.box
                       else Storage('WITHDRAW', missing.position, len(snapshot.party)))
    elif extra is not None and len(snapshot.party) > 1:
        if snapshot.box_counts[snapshot.active_box] < 20:
            policy.menu = Storage('DEPOSIT', extra, len(snapshot.party))
        else:
            box = next((i for i, count in enumerate(snapshot.box_counts) if count < 20), None)
            spare = policy.release_target(snapshot) if box is None else None
            if box is not None:
                policy.menu = ChangeBox(box)
            elif spare is not None:
                policy.menu = (ChangeBox(spare.box) if spare.box != snapshot.active_box
                               else Release(spare.box, spare.position, [spare.species, spare.trainer_id, list(spare.dvs)]))
            else:
                return blocked(policy)
    else:
        return blocked(policy)
    exhausted(policy, pc_key(policy.collection['activity_team']), BLOCKED_LIMIT, events=('press',))
    return 'a'


def blocked(policy):
    team = policy.collection['activity_team']
    if exhausted(policy, pc_key(team), BLOCKED_LIMIT):
        stand_down(policy, team_key(team))
    return 'b'
