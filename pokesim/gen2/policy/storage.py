"""Rate the PC and choose what the Generation II policy releases or stores."""
from __future__ import annotations

from dataclasses import replace

from pokecore.gen2.state import trainer_id
from ..menus import Release
from ..navigation import field_moves
from .state import Goal


def goes_first(policy, snapshot):
    """Whether a League run, or while a catch still has a place the trade a copy is held for or a short visit, ends before a
    visit that makes room starts."""
    from ..collection import league_run_under_way
    from ..release import TRADE_HOLDS
    from ..turns import visiting
    return (league_run_under_way(policy) or visiting(policy, snapshot) or getattr(policy.goal, 'key', '').startswith('league_')
            or any((policy.collection.get(TRADE_HOLDS) or {}).values()) and snapshot.can_catch)


class StoragePart:
    def storage_units(self, snapshot):
        """The ledger's next box unit and the next one that can go straight from the box."""
        from ..ledger import UNEQUIP, storage_unit
        from ..standdown import monitor
        # Only unequip stand-downs are read, since a deep save has hundreds of others.
        tracker = monitor(self)
        refused = frozenset(key for key, until in self.blocked.items() if until > self.clock)
        stood = frozenset(key for key in tracker.stood_down()
                          if key.startswith(UNEQUIP) and tracker.standing_down(key, self.clock))
        key = (self.rating_key(snapshot), tuple(sorted(snapshot.pockets.items())), refused, stood,
               tuple(self.collection.get('prerequisites', ())), self.decisions // 600)
        if self.release_cache[0] != key:
            self.release_cache = (key, (storage_unit(self, snapshot), storage_unit(self, snapshot, direct=True)))
        return self.release_cache[1]

    def player_id(self):
        """The player's trainer id, or None without the cartridge's memory."""
        return trainer_id(self.memory, self.data.game) if self.memory is not None else None

    def release_owners(self):
        """The original trainers whose Pokémon may be released: the player and the linked adventures. Without the
        cartridge's memory the rules ignore the trainer."""
        from ...trade.partners import owners
        return owners(self.player_id(), self.trade_partners())

    def rating_key(self, snapshot):
        """Everything the PC values read. A new input to the rating must be added here."""
        from ..release import hunt_focus, plan_partners
        from ..requests import families
        preferences = self.trade_preferences()
        return (snapshot.party, snapshot.stored, getattr(snapshot, 'active_box', None), tuple(sorted(self.demand.items())), self.visit_team.keys,
                frozenset(getattr(snapshot, 'owned', ()) or ()), hunt_focus(self.collection),
                tuple(sorted(map(str, plan_partners(self.collection, families(self))))), self.release_owners(),
                tuple(sorted((key, (value or {}).get('state')) for key, value in preferences.items())),
                tuple(sorted((self.collection.get('let_go') or {}).items())),
                frozenset(self.league_marks()) if hasattr(self, 'league_marks') else frozenset(),
                tuple(sorted(self.release_requests().items())) if hasattr(self, 'release_requests') else (),
                self.pc_favor() if hasattr(self, 'pc_favor') else None, getattr(self, 'wanted_shinies', frozenset()))

    def pc_rated(self, snapshot, marks=frozenset(), extra=()):
        """Every Pokémon scored as the next release scores it (pcvalue.py), kept until rating_key changes. A
        rating with League reward ``marks`` or ``extra`` rows is kept apart, so a wild battle rates its catch
        once per encounter."""
        from ..release import release_rated
        key = self.rating_key(snapshot)
        plain = lambda: self.facts.answer('pc rating', key, lambda: release_rated(  # noqa: E731
            self, snapshot, last=self.facts.last('pc rating')))
        if marks or extra:
            return self.facts.answer('pc rating with extra', key, lambda marks, extra: release_rated(
                self, snapshot, marks=marks, extra=extra) if marks else plain().adding(extra), marks, extra)
        return plain()

    def release_target(self, snapshot):
        """The spare duplicate to release next straight from the box, or None."""
        unit = self.storage_units(snapshot)[1]
        return unit.detail if unit else None

    def storage_target(self, snapshot):
        """A spare to release, or one whose item comes off first. None when nothing can free a slot."""
        return self.storage_units(snapshot)[0]

    def trade_spare(self, snapshot, protect=(), wished=(), refused=()):
        """The spare to release so a trade can be prepared with every box full, or None.

        ``protect`` trade keys stay as if set to Keep, a ``wished`` species counts as stock and a ``refused``
        Pokémon (ledger.member) is passed over.
        """
        from ...pcvalue import queue
        from ..ledger import kept_item, member
        from ..release import _keys, release_rated
        from pokecore.identity import same
        from ...trade.preferences import base
        preferences = dict(self.trade_preferences())
        if protect:
            # An old key names its Pokémon by trainer and DVs only. A twin key keeps every twin.
            for mon in snapshot.stored:
                own = _keys(mon)[0]
                if any(same(own, base(key)) for key in protect):
                    preferences[own] = {'state': 'locked'}
        return next((row.entry.record for row in queue(release_rated(self, snapshot, wished, preferences))
                     if member(row.entry.record) not in refused
                     and kept_item(self.data, snapshot, row.entry.record) is None
                     and self.allowed(Release(row.entry.record.box, row.entry.record.position), snapshot)), None)

    def no_room(self, snapshot):
        return (not snapshot.can_catch and all(count >= 20 for count in snapshot.box_counts)
                and self.storage_target(snapshot) is None)

    def release_goal(self, snapshot, mem, releasing=False):
        """The PC visit that releases spares while box slots are wanted. ``releasing`` says one is under way, which
        frees slots up to the refill mark."""
        from ...planning.ledger import box_wanted
        from ..release import headroom, pending, refill_takes
        unequipping = bool(self.collection.get('unequip')) or pending(self, snapshot)
        # A catch goes to a free party slot first, so a new visit counts those as room.
        room = headroom(snapshot) + (0 if releasing else max(6 - len(snapshot.party), 0))
        if (not (box_wanted(room, releasing) or unequipping) or self.in_league(snapshot) or self.in_transmitter_room(snapshot)
                or snapshot.map == self.data.map_ids['POKECENTER_2F'] or self.collection.get('time_capsule_restore')
                or self.collection.get('tower') or snapshot.bug_contest):
            return None
        if not releasing and goes_first(self, snapshot):
            return None
        target = self.storage_target(snapshot)
        if target is None and not unequipping:
            return None
        if releasing and not unequipping and not refill_takes(self, snapshot, target.detail.box, target.detail.position):
            return None
        goal = self.storage_goal(snapshot)
        if goal.key != 'storage':
            return None
        goal = replace(goal, key='collection_release', label='Make room in storage', lead='keep')
        return None if self.no_route_waiting(goal) else goal

    def storage_goal(self, snapshot):
        region = self.travel_region(snapshot)
        # The walk's own search key (navigation.walk) plus the region and Ice Path.
        inputs = (snapshot.map, region, field_moves(snapshot), frozenset(self.nav.failed_edges),
                  'ice_path' in self.completed)
        tied, fallback = self.facts.answer('storage places', inputs, lambda: self.storage_places(snapshot, region))
        if not tied:
            if snapshot.map == self.data.map_ids['POKECENTER_2F']:
                return Goal('return_from_cable', 'Return downstairs after the Cable Club', 'POKECENTER_2F', 0, 7)
            mid, x, y = fallback
        else:
            # Two equally near Pokémon Centers can swap places at a warp. Keeping the pick stops the walk turning back.
            kept = getattr(self, 'storage_pick', None)
            mid, x, y = kept if kept in tied else min(tied)
            self.storage_pick = (mid, x, y)
        return Goal('storage', 'Prepare a place for a field move partner', self.data.maps[mid]['constant'], x, y, 'up')

    def storage_places(self, snapshot, region):
        """The nearest Pokémon Center PCs by maps walked, as (map, x, y), and a fallback when no walk reaches one."""
        choices, unreachable = [], []
        for mid, entry in self.data.maps.items():
            if not entry['constant'].endswith('POKECENTER_1F'):
                continue
            pcs = [(index % entry['width'], index // entry['width'] + 1)
                   for index, tile in enumerate(entry['collision']) if tile == 0x93]
            # For a cartridge restored where no route is known, such as a cable room.
            unreachable.extend((entry['region'] != region, mid, x, y) for x, y in pcs)
            if entry['region'] != region:
                continue
            if entry['constant'] == 'BLACKTHORN_POKECENTER_1F' and 'ice_path' not in self.completed:
                continue
            route = self.nav.walk(snapshot, mid)
            if route is None:
                continue
            choices.extend((len(route), mid, x, y) for x, y in pcs)
        if not choices:
            return (), min(unreachable)[1:]
        nearest = min(choices)[0]
        return tuple(choice[1:] for choice in choices if choice[0] == nearest), None
