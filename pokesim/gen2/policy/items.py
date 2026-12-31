"""Use healing and cure items for the Generation II policy."""
from __future__ import annotations

from ...planning.medicine import battle_medicine, cheapest_cure, fallen_fighter
from ..menus import Remedy, UseOn
from .battle import transformed


class ItemPart:
    def league_items(self, snapshot):
        """Use the next item between League rooms (planning/boss.py treatment)."""
        from ..ledger import league_treatment
        found = league_treatment(self.data, snapshot)
        if found is None:
            return False
        slot, item, move = found
        count = dict(snapshot.items)[item]
        task = UseOn(item, slot, count, move) if move is not None else Remedy(item, slot, count)
        return self._start(task, snapshot)

    def field_cure(self, snapshot, league=False):
        return any(mon.status and not mon.egg and self._give(snapshot, slot, cheapest_cure, mon, league)
                   for slot, mon in enumerate(snapshot.party))

    def _give(self, snapshot, slot, choose, mon, option):
        """Start the item ``choose`` picks from the bag for ``mon`` in ``slot``. An item the game refused is left
        out, or a battle would rebuild it forever and press nothing."""
        from ..ledger import medicines
        items = dict(snapshot.items)
        bag = [row for row in medicines(self.data, items)
               if self.allowed(Remedy(row.item, slot, items[row.item]), snapshot)]
        item = choose(bag, mon, option)
        return item is not None and self._start(Remedy(item, slot, items[item]), snapshot)

    def remedy(self, snapshot, active, opponent):
        """Use an item in battle, on the battler in slot ``active`` or on a fainted fighter."""
        from ..champion_shop import elixir
        if active >= len(snapshot.party):
            return False
        mon, items = transformed(self.reads.player, snapshot.party[active]), dict(snapshot.items)
        restore = elixir(self.data, snapshot, snapshot.party[active])
        if restore and self._start(Remedy(restore, active, items[restore]), snapshot):
            return True
        incoming = self.next_hit(snapshot, mon)
        if self._give(snapshot, active, battle_medicine, mon, incoming):
            return True
        if snapshot.in_battle != 2:
            return False
        wins = self._best_scores([mon], opponent)[0] >= snapshot.enemy_hp
        fallen = fallen_fighter(snapshot.party, active, mon.hp, incoming, wins)
        return fallen is not None and any(
            self._start(Remedy(item, fallen, items[item]), snapshot)
            for item in (self.data.items['REVIVE'], self.data.items['MAX_REVIVE']) if items.get(item))
