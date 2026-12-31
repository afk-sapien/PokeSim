"""Incremental travel and PC work using game inputs before a Cable Club session."""
from __future__ import annotations

from dataclasses import asdict
import logging
import time

from pokecore.gen1 import W_FACING, W_LINK_STATE, W_WALK_COUNTER
from pokecore.shortcuts import ChangeBox, DepositPokemon, WithdrawPokemon

from .policy import Action, stack_pointer
from .requests import queue_of
from pokecore.centers import CENTERS
from ..pc_list import guarded
from ..policies.navigation import Navigator
from ..policies.collection import LEAGUE
from ..policies.team import reserve_to_deposit, stays_in_party
from ..ram import read_snapshot
from ..screen import Screen
from ..shortcuts import ShortcutRunner, gen1_ui
from pokecore.identity import dex_of, legacy, same
from ..trade import PREPARATION_FRAMES
from ..trade.preferences import (FRIEND, KEEP, answers, apply, base, identity, kin, leaves_room, merged, only_match,
                                 stamped, tagged)
from ..web.pokedex import live_status

log = logging.getLogger(__name__)
KEY = 'interaction_preparation'
ACTIVE = {'travelling', 'storage', 'rendezvous'}
CENTER = 89
PC = (CENTER, 13, 4)
# Cut, Fly, Surf and Strength. Flash is not one: a dark cave is walkable without it.
FIELD_MOVES = (15, 19, 57, 70)
# Field moves the game brings back from the PC, cheapest to lose first.
RECOVERABLE = (15, 70, 57)


def with_queued_kept(preferences, snapshot, policy):
    """``preferences`` with each Pokémon the request queue asks for kept, so no trade releases it for room."""
    requests = queue_of(policy)
    if snapshot is None or requests is None or not requests.keys:
        return preferences
    held = [asdict(mon) for mon in snapshot.party] + snapshot.storage_entries()
    return {**preferences, **{identity(mon): {'state': KEEP} for mon in held if requests.protects(mon)}}


def room_for(emu, preferences, sp=None):
    """The question whether the boxed Pokémon of a trade key can reach the party (preferences.leaves_room). Without the
    stack pointer ``sp`` pc_list guards some slots."""
    snapshot = getattr(emu, 'snapshot', None)
    if (len(getattr(snapshot, 'party', ())) < 6 or not getattr(snapshot, 'box_full', False)
            or getattr(snapshot, 'next_free_box', 0) is not None):
        return lambda key: True
    avoid = guarded(snapshot, sp)
    keys = {(mon['box'], mon['position']): identity(mon) or '?' for mon in snapshot.storage_entries()}

    def spare(kept=frozenset()):
        return emu.policy.release_choice(snapshot, avoid | kept, merged(preferences))
    first = keys.get(spare())
    return leaves_room(first, lambda: spare({slot for slot, key in keys.items() if kin(key) == kin(first)}),
                       lambda key: Preparation(emu, {'trade_key': key})._release_choice(snapshot, avoid, None))


def answering(snapshot, preferences, key):
    """Every party and box slot a trade key names, party first, as (location, index, listed row)."""
    payload = apply(live_status(snapshot.to_dict()), preferences)
    party = payload['party']
    stored = (payload.get('storage') or {}).get('pokemon', [])
    matches = [('party', i, mon) for i, mon in enumerate(party) if answers(mon, key)]
    matches += [('box', mon['position'] - 1, {**mon, 'box': mon['box'] - 1})
                for mon in stored if answers(mon, key)]
    return matches


def selection(snapshot, preferences, key, copies=None, slot=None):
    """The Pokémon a trade key names, as answering lists it. ``copies`` and ``slot`` are only_match's."""
    return only_match(answering(snapshot, preferences, key if slot is None else tagged(key)), key, copies, slot,
                      unclear='The selected Pokémon cannot be identified uniquely')


def begin(emu, trade_key, transaction_id, max_frames=PREPARATION_FRAMES, manual=False, protect=(), wished=()):
    previous = emu.store.get(KEY)
    if previous and previous.get('id') == transaction_id:
        if previous.get('trade_key') != trade_key:
            raise ValueError('The preparation ID already names another Pokémon')
        return previous
    if previous and previous.get('restore'):
        # A new trade outranks putting the last partner back.
        previous = None
    if emu.store.get('trade_hold') or previous and previous.get('phase') in ACTIVE:
        raise ValueError('Another interaction has reserved this adventure')
    if emu.paused or emu.manual_mode:
        raise ValueError('Resume autonomous play before preparing a trade')
    snapshot = read_snapshot(emu.pb.memory, emu.frame)
    if not snapshot.valid or not snapshot.started:
        raise ValueError('Wait for a valid started adventure')
    if not isinstance(trade_key, str) or len(legacy(trade_key)) != 24:
        raise ValueError('Choose an identifiable Pokémon')
    # A manual trade is the owner's own choice, so trade preferences and party protection do not apply.
    preferences = {} if manual else emu.store.trade_preferences()
    location, position, chosen = selection(snapshot, preferences, trade_key)
    copies = len(answering(snapshot, preferences, trade_key))
    if location == 'box' and (chosen['box'], position) in guarded(snapshot, stack_pointer(emu.pb)):
        raise ValueError('The PC list cannot reach this Pokémon. A nickname in its box '
                         'stops the list from drawing, so it cannot be withdrawn')
    if location != 'box' and not manual:
        # Also when an interchangeable twin of the boxed spare is in the party.
        raise ValueError('Choose a boxed spare. Active party members are protected')
    if type(max_frames) is not int or not 60 <= max_frames <= 216000:
        raise ValueError('Invalid preparation frame budget')
    state = {'id': transaction_id, 'trade_key': trade_key, 'phase': 'travelling',
             'started_at': time.time(), 'copies': copies,
             'elapsed_frames': 0, 'max_frames': max_frames, 'party_slot': None, 'selected_key': trade_key,
             'protect': sorted(set(protect)), 'wished': sorted(set(wished))}
    if manual:
        state.update(manual=True, from_party=location == 'party')
        if location == 'party' and stamped(trade_key):
            state['slot'] = position
    if not overworld_ready(snapshot, Screen(emu.pb.memory).kind(snapshot)):
        state.update(waiting_for='overworld',
                     waiting_reason=('Finishing the League run before travelling to the Cable Club'
                                     if snapshot.map in LEAGUE else
                                     'Finishing the current battle or menu before travelling to the Cable Club'))
    emu.store.set(KEY, state)
    emu.preparation = Preparation(emu, state)
    if not state.get('waiting_for'):
        emu.input_epoch += 1
    return state


def begin_restore(emu, prepared):
    """After a released trade, swap the received Pokémon for the field-move holder the trade stored.

    Without it the next field move on a route withdraws the holder into a party where no one else may go.
    Returns the new state, or None when there is nothing to restore.
    """
    holder = prepared.get('stored_holder')
    if not holder or prepared.get('manual') or emu.paused or emu.manual_mode:
        return None
    snapshot = read_snapshot(emu.pb.memory, emu.frame)
    if not snapshot.valid:
        return None
    before = set(prepared.get('party_keys') or ())
    preferences = emu.store.trade_preferences()
    # party_keys are family keys. A received twin of a party member is not told apart, so nothing is restored.
    received = [mon for mon in apply(live_status(snapshot.to_dict()), preferences)['party']
                if mon['trade_key'] and base(mon['trade_key']) not in before]
    if len(received) != 1 or received[0]['trade_locked']:
        return None
    try:
        selection(snapshot, preferences, holder)
    except ValueError:
        return None
    state = {'id': prepared['id'], 'trade_key': holder, 'selected_key': holder,
             'received_key': received[0]['trade_key'], 'copies': len(answering(snapshot, preferences, holder)),
             'restore': True, 'phase': 'storage' if snapshot.map in CENTERS else 'travelling', 'started_at': time.time(),
             'elapsed_frames': 0, 'max_frames': PREPARATION_FRAMES, 'party_slot': None, 'protect': [], 'wished': []}
    emu.store.set(KEY, state)
    emu.preparation = Preparation(emu, state)
    emu.input_epoch += 1
    return state


def overworld_ready(snapshot, kind):
    return (snapshot.valid and snapshot.started and not snapshot.in_battle
            and snapshot.map not in LEAGUE and not snapshot.textbox
            and not snapshot.start_menu and kind == 'overworld')


def restore(emu):
    state = emu.store.get(KEY)
    if state and state.get('restore'):
        # The trade is done. The game withdraws the holder when a route needs its move.
        emu.store.set(KEY, None)
        return
    if state and state.get('phase') in ACTIVE and not emu.store.get('trade_hold'):
        emu.paused = True
        emu.preparation = None


def cancel(emu, transaction_id):
    state = emu.store.get(KEY)
    if not state or state.get('id') != transaction_id:
        raise ValueError('Unknown preparation')
    if emu.store.get('trade_hold'):
        raise ValueError('Abort the prepared interaction through its coordinator')
    if state['phase'] in ACTIVE:
        state = {**state, 'phase': 'cancelled'}
        emu.store.set(KEY, state)
        emu.preparation = None
        emu.input_epoch += 1
        emu.policy.on_restore()
        emu.paused = False
    return state


class Preparation:
    def __init__(self, emu, state):
        self.emu = emu
        self.state = dict(state)
        self.nav = Navigator()
        from ..policies.travel import TravelPolicy
        self.traveller = TravelPolicy(tuple(center['pc'] for center in CENTERS.values()), requests=queue_of(emu.policy))
        self.traveller.trade_preferences = lambda: merged(emu.store.trade_preferences())
        self.last_frame = emu.frame
        self.persist_frame = emu.frame
        self.last_progress = emu.frame
        self.signature = None
        self.operation = None
        self.target_box = None
        self.deposit_key = state.get('received_key')
        self.invalid_since = None
        self.selection_wait_since = None
        self.walk_wait_since = None
        self.storage_cleanup = None
        self.shortcut = ShortcutRunner()

    def _preferences(self):
        return {} if self.state.get('manual') else self.emu.store.trade_preferences()

    def _selection(self, snap):
        """A copy a stamped key names is followed by its slot once it is in the party."""
        found = selection(snap, self._preferences(), self.state['trade_key'], self.state.get('copies'),
                          self.state.get('slot'))
        if found[0] == 'party' and stamped(self.state['trade_key']) and self.state.get('slot') is None:
            self.state['slot'] = found[1]
            self._save()
        return found

    def _save(self):
        self.emu.store.set(KEY, self.state)
        self.persist_frame = self.emu.frame

    def details(self, strategy):
        from ..policies.progression import Goal
        phase = self.state['phase']
        if self.state.get('waiting_for'):
            reason = self.state['waiting_reason']
        elif self.state.get('restore'):
            reason = 'Put the field-move partner back in the party after the trade'
        else:
            reason = {
                'travelling': 'Reach a Pokémon Center for the agreed exchange',
                'storage': 'Prepare the selected Pokémon at the PC',
                'rendezvous': 'Meet at the Cable Club counter',
            }.get(phase, 'Prepare the agreed exchange')
        return {**strategy, 'objective': Goal('cable_prepare', 'Prepare a Cable Club trade', reason).to_dict(),
                'action': 'trade preparation', 'reason': reason, 'next': None,
                'expectation': None, 'route': [], 'preparation_phase': phase}

    def _phase(self, phase):
        if phase != self.state['phase']:
            self.state['phase'] = phase
            self._save()

    def _fail(self, error):
        if self.state.get('restore'):
            # The trade was already released, so a failed restore leaves the holder in the PC and nothing to report.
            self.emu.store.set(KEY, None)
        else:
            self.state.update(phase='failed', error=str(error))
            self._save()
        self.emu.preparation = None
        self.emu.input_epoch += 1
        self.emu.policy.on_restore()
        return [Action(None, 0, 12)]

    @staticmethod
    def _select(screen, index, scroll=False):
        current = screen.menu_index + (screen.scroll if scroll else 0)
        return [Action('a' if current == index else 'down' if current < index else 'up', 6, 12)]

    def _walk(self, ctx, targets):
        snap = ctx.snapshot
        pos = (snap.map, snap.x, snap.y)
        moving = bool(ctx.mem[W_WALK_COUNTER])
        self.nav.observe(pos, snap.frame, moving, interrupted=bool(snap.in_battle or snap.textbox or snap.start_menu))
        if moving:
            return [Action(None, 0, 4)]
        self.nav.update_story(snap)
        # This controller only walks and works PC menus. It cannot use a field move.
        self.nav.can_surf = False
        self.nav.can_cut = False
        self.nav.update_live(snap, ctx.mem)
        direction = self.nav.route(pos, targets, snap.frame)
        if direction is None:
            if self.walk_wait_since is None:
                self.walk_wait_since = snap.frame
            if snap.frame - self.walk_wait_since < 600:
                return [Action(None, 0, 12)]
            raise ValueError(f'No supported walking route to the Cable Club is available yet at {pos}')
        self.walk_wait_since = None
        return self.nav.press(pos, direction, snap.frame, ctx.mem)

    def step(self, ctx):
        try:
            return self._step(ctx)
        except ValueError as error:
            return self._fail(error)

    def _step(self, ctx):
        snap = ctx.snapshot
        self.state['elapsed_frames'] += max(0, snap.frame - self.last_frame)
        self.last_frame = snap.frame
        # The budget is game frames only, so a slow pace or a replay never changes when it runs out.
        if self.state['elapsed_frames'] > self.state['max_frames']:
            raise ValueError('Cable Club preparation exceeded its travel deadline')
        screen = Screen(ctx.mem)
        kind = screen.kind(snap)
        signature = (snap.map, snap.x, snap.y, kind, screen.text, screen.menu_index, screen.scroll,
                     snap.in_battle, tuple((mon.hp, mon.status, mon.pp) for mon in snap.party))
        if signature != self.signature:
            self.signature = signature
            self.last_progress = snap.frame
        if not self.state.get('waiting_for') and snap.frame - self.last_progress > 3600:
            log.warning('A trade preparation stopped on map %s at %s, %s, screen %s, step %s', snap.map, snap.x, snap.y,
                        kind, self.state['phase'])
            raise ValueError('Cable Club preparation stopped making progress')
        if snap.frame - self.persist_frame > 300:
            self._save()
        if not snap.valid:
            self.invalid_since = self.invalid_since or snap.frame
            if snap.hp_overflow_only and snap.map in CENTERS and not snap.in_battle:
                if snap.frame - self.invalid_since > 3600:
                    raise ValueError('The nurse could not restore the withdrawn partner')
                from ..policies.progression import healing_goal
                target = next(target for target in healing_goal(snap).targets if target[0] == snap.map)
                if (snap.map, snap.x, snap.y) == target:
                    if kind in {'heal', 'yes_no'}:
                        return self._select(screen, 0)
                    if kind != 'overworld':
                        return [Action('a', 6, 24)]
                    return [Action('a' if ctx.mem[W_FACING] == 4 else 'up', 6, 18)]
                if kind != 'overworld' or snap.textbox or snap.start_menu:
                    return [Action('b', 6, 18)]
                return self._walk(ctx, (target,))
            if snap.frame - self.invalid_since > 180:
                raise ValueError('The game state remained invalid during preparation')
            return [Action(None, 0, 12)]
        self.invalid_since = None
        if self.state.get('waiting_for'):
            location, _, _ = self._selection(snap)
            if location != 'box' and not self.state.get('manual'):
                raise ValueError('The selected boxed spare moved before Cable Club preparation began')
            if not overworld_ready(snap, kind):
                return list(self.emu.policy.step(ctx))
            self.state.pop('waiting_for')
            self.state.pop('waiting_reason', None)
            self.last_progress = snap.frame
            self._save()
        if snap.in_battle:
            return list(self.traveller.step(ctx))
        for runner in (self.shortcut, self.storage_cleanup and self.storage_cleanup.shortcut):
            if runner and runner.active:
                if runner is not self.shortcut and self.storage_cleanup.release_changed(snap):
                    return [Action('b', 6, 18)]
                if runner is self.shortcut and self.operation == 'deposit' and len(snap.party) >= 6:
                    self._storage_reserve(snap)     # Fails when the reserve moved or became protected.
                actions = runner.step(ctx.mem, gen1_ui(ctx.sp), snap.frame)
                if actions:
                    return actions
        try:
            location, index, mon = self._selection(snap)
        except ValueError as error:
            # A PC transfer updates party and box records on different frames, so let it settle with no input.
            if (str(error) != 'The selected Pokémon cannot be identified uniquely'
                    or self.operation not in {'deposit', 'withdraw', 'change_box'}
                    or snap.map not in CENTERS or kind == 'overworld'):
                raise
            if self.selection_wait_since is None:
                self.selection_wait_since = snap.frame
            if snap.frame - self.selection_wait_since >= 180:
                raise
            return [Action(None, 0, 12)]
        self.selection_wait_since = None
        pos = (snap.map, snap.x, snap.y)
        if location == 'party' and self.state.get('manual') and pos[0] not in CENTERS:
            self._phase('travelling')
            return list(self.traveller.step(ctx))
        if location == 'party' and self.state.get('restore'):
            if kind != 'overworld' or snap.textbox or snap.start_menu:
                return [Action('b', 6, 18)]
            self.emu.store.set(KEY, None)
            self.emu.preparation = None
            self.emu.input_epoch += 1
            self.emu.policy.on_restore()
            return [Action(None, 0, 12)]
        if location == 'party':
            self._phase('rendezvous')
            if kind != 'overworld' or snap.textbox or snap.start_menu:
                return [Action('b', 6, 18)]
            if snap.map not in CENTERS:
                raise ValueError('The prepared partner left its Cable Club center')
            rendezvous = CENTERS[snap.map]['rendezvous']
            if pos != rendezvous:
                return self._walk(ctx, (rendezvous,))
            if ctx.mem[W_LINK_STATE] != 0:
                raise ValueError('The game is already in an incompatible link state')
            self.state['party_slot'] = index
            self.state['party_keys'] = [identity(member) for member in live_status(snap.to_dict())['party']]
            self.emu._trade('prepare', self.state['id'])
            self.state['phase'] = 'ready'
            self._save()
            self.emu.preparation = None
            return []
        if pos[0] not in CENTERS:
            self._phase('travelling')
            return list(self.traveller.step(ctx))
        self._phase('storage')
        if len(snap.party) >= 6:
            self._storage_reserve(snap)
        cleanup = self._storage_make_room(ctx, screen, kind)
        if cleanup is not None:
            return cleanup
        self.target_box = mon['box']
        if len(snap.party) >= 6:
            if snap.box_full:
                self.target_box = snap.next_free_box
                if self.target_box is None:
                    raise ValueError('Every PC box is full. A free slot is needed to prepare this trade')
            else:
                self.target_box = snap.active_box
        if kind == 'overworld':
            pc = CENTERS[snap.map]['pc']
            if pos != pc:
                return self._walk(ctx, (pc,))
            if ctx.mem[W_FACING] != 4:
                return [Action('up', 4, 8)]
            return [Action('a', 6, 18)]
        if kind == 'pc_root':
            return self._select(screen, 0)
        if kind == 'change_box':
            if self.operation != 'change_box':
                return [Action('b', 6, 18)]
            if snap.active_box == self.target_box:
                return [Action(None, 0, 12)]
            return self._select(screen, self.target_box)
        if kind == 'yes_no':
            if 'GONE FOREVER' in screen.text or 'RELEASED' in screen.text:
                raise ValueError('Unexpected destructive PC menu during preparation')
            if self.operation != 'change_box':
                return [Action('b', 6, 18)]
            return self._select(screen, 0)
        if kind == 'pc' and not (screen.cursor and screen.cursor[0] == 10):
            if snap.active_box != self.target_box:
                self.operation = 'change_box'
                actions = self.shortcut.start(ChangeBox(self.target_box), ('change_box', self.target_box, snap.frame),
                                              snap.frame, ctx.mem, gen1_ui(ctx.sp),
                                              'Change to the box for the trade')
                return actions or self._select(screen, 3)
            self.operation = 'deposit' if len(snap.party) >= 6 else 'withdraw'
            if not self._storage_operation_ready(snap, mon):
                return [Action('b', 6, 18)]
            return self._transfer(ctx, snap)
        if kind == 'dialogue':
            if self.operation and 'WITHDRAW' in screen.text and 'What' in screen.text:
                return [Action(None, 0, 12)]
            return [Action('a', 6, 24)]
        return [Action('b', 6, 18)]

    def _transfer(self, ctx, snap):
        operation = self.operation
        machine = (DepositPokemon(self._storage_reserve(snap)) if operation == 'deposit'
                   else WithdrawPokemon(self._selection(snap)[1]))

        def done(result, finished):
            if not result.completed:
                raise ValueError(f'The PC could not {operation} for this trade: {result.outcome}')

        actions = self.shortcut.start(machine, (operation, snap.frame), snap.frame, ctx.mem,
                                      gen1_ui(ctx.sp), f'{operation} for the trade', done)
        return actions or [Action(None, 0, 12)]

    def _storage_make_room(self, ctx, screen, kind):
        snap = ctx.snapshot
        full = len(snap.party) >= 6 and snap.box_full and snap.next_free_box is None
        if not full:
            if self.storage_cleanup is not None:
                if kind != 'overworld' or snap.textbox or snap.start_menu:
                    return [Action('b', 6, 18)]
                self.storage_cleanup = None
                self.operation = None
            return None
        if self.storage_cleanup is None:
            from ..policies.strategic import StrategicPolicy
            # It only works the menus. The game's own policy knows what may go.
            self.storage_cleanup = StrategicPolicy()
            self.storage_cleanup.release_choice = self._release_choice
            self.storage_cleanup.collection.let_go = self.emu.policy.collection.let_go
        self.storage_cleanup.sp = ctx.sp
        if self.storage_cleanup._release_target(snap) is None:
            raise ValueError('Every PC box is full and no unprotected spare duplicate can make room for this trade')
        pc = CENTERS[snap.map]['pc']
        if kind == 'overworld':
            if (snap.map, snap.x, snap.y) != pc:
                return self._walk(ctx, (pc,))
            if ctx.mem[W_FACING] != 4:
                return [Action('up', 4, 8)]
            return [Action('a', 6, 18)]
        from ..policies.progression import Goal
        self.storage_cleanup.goal = Goal('party_release', 'Make room for the trade',
                                         'Release one unprotected spare duplicate to free a party slot',
                                         (pc,), 'up', True)
        self.storage_cleanup.menu_context = 'pc'
        self.storage_cleanup.mem, self.storage_cleanup.sp = ctx.mem, ctx.sp
        actions = list(self.storage_cleanup._dispatch(snap, screen, kind, ctx.mem))
        # The journal quotes the adventure's own policy, and only that one is saved.
        self.emu.policy.released_note = self.storage_cleanup.released_note
        self.emu.policy.collection.let_go = self.storage_cleanup.collection.let_go
        return actions

    def _release_choice(self, snapshot, avoid, _):
        return self.emu.policy.release_choice(snapshot, avoid | self._spoken_for(snapshot), self._storage_preferences())

    def _storage_preferences(self):
        # The release policy knows Pokémon by family key, so a twin key keeps every twin of the partner.
        preferences = merged(self.emu.store.trade_preferences())
        wished = set(self.state.get('wished') or ())
        snapshot = getattr(self.emu, 'snapshot', None)

        def offer(key):
            # A lock and a friend's mark keep it longer than a wish does.
            if (preferences.get(key) or {}).get('state') not in (KEEP, FRIEND):
                preferences[key] = {'state': 'offered'}
        offer(base(self.state['trade_key']))
        if snapshot is not None:
            for mon in [asdict(mon) for mon in snapshot.party] + snapshot.storage_entries():
                own = identity(mon)
                if own and (self._in_a_trade(own) or dex_of(mon) in wished):
                    offer(own)
        return with_queued_kept(preferences, snapshot, getattr(self.emu, 'policy', None))

    def _in_a_trade(self, own):
        """Whether the family key ``own`` names the Pokémon this trade sends or one in another chosen trade. A
        preparation begun by an older release names its Pokémon by trainer and DVs only."""
        return any(same(own, base(key)) for key in (self.state['trade_key'], *(self.state.get('protect') or ())))

    def _spoken_for(self, snapshot):
        """The boxed slots no cleanup empties. The copies in them still count as held (pcvalue.rate)."""
        return frozenset((mon['box'], mon['position']) for mon in snapshot.storage_entries()
                         if (own := identity(mon)) and self._in_a_trade(own))

    def _storage_operation_ready(self, snap, offered):
        if self.operation == 'deposit':
            return len(snap.party) >= 6 and not snap.box_full
        if self.operation == 'withdraw':
            return len(snap.party) < 6 and snap.active_box == offered['box']
        return False

    def _storage_reserve(self, snap):
        # Keys and settings as the collection lists them, so a twin's own setting stays with it.
        party = apply(live_status(snap.to_dict()), self._preferences())['party']
        keys = [mon['trade_key'] for mon in party]
        states = [mon['trade_preference'] for mon in party]
        protected = {'locked', 'offered', 'withdrawn'}
        strongest = max(range(len(snap.party)), key=lambda i: snap.party[i].level)
        free = [i for i, mon in enumerate(snap.party)
                if i != strongest and keys[i] and keys.count(keys[i]) == 1
                and not stays_in_party(snap, mon)
                and states[i] not in protected]
        only = {i: {move for move in snap.party[i].moves if move in FIELD_MOVES
                    and not any(move in other.moves for j, other in enumerate(snap.party) if j != i)}
                for i in free}
        safe = [i for i in free if not only[i]]
        rank = {}
        if not safe and not self.state.get('manual'):
            # The game withdraws a Cut, Strength or Surf partner from the PC when it needs one, so a holder of
            # only those may wait there. Fly stays.
            safe = [i for i in free if only[i] <= set(RECOVERABLE)]
            rank = {i: max(RECOVERABLE.index(move) for move in only[i]) for i in safe}
        if not safe and self.state.get('manual'):
            # A manual trade may send any reserve to the PC. It only has to be identifiable.
            safe = [i for i in range(len(snap.party)) if keys[i] and keys.count(keys[i]) == 1]
        if self.state.get('restore'):
            # Only the received Pokémon goes back to the PC.
            safe = [i for i in range(len(snap.party)) if keys[i] and keys.count(keys[i]) == 1
                    and states[i] != KEEP]
        if self.deposit_key is not None:
            # A deposit in flight can show the reserve in its box too, which lists it as a twin for a frame.
            slots = [i for i in safe if answers(party[i], self.deposit_key)]
            if len(slots) != 1:
                raise ValueError('The reserve needed for this trade moved or became protected')
            return slots[0]
        preferred = reserve_to_deposit(snap)
        candidate = preferred if preferred in safe else min(
            safe, key=lambda i: (rank.get(i, 0), snap.party[i].level), default=None)
        if candidate is None:
            raise ValueError('No safe unprotected reserve can leave the party for this trade')
        self.deposit_key = keys[candidate]
        if rank:
            # The holder returns to the party in the same PC visit once the trade is released.
            self.state['stored_holder'] = keys[candidate]
            self._save()
        return candidate
