"""Prepare a boxed Gen II offer with ordinary travel and PC controls."""
import logging

from ..trade import PREPARATION_FRAMES
from ..trade.preferences import answers, apply, only_match, stamped, tagged
from .teams import key as team_key
from ..planning.ledger import FIELD_MOVES
from ..runtime.policy import Action, PolicyContext, stack_pointer
from .menus import ChangeBox, Give, Release, Remedy, Storage, Take, asks_to_give_up, drop_menu, gives_up
from .navigation import can_surf
from pokecore.gen2.ram import Memory, read_snapshot
from pokecore.shortcuts import current_screen
from pokecore.shortcuts.machine import BACKABLE
from .views import mon_view
from .world import update as update_world

log = logging.getLogger(__name__)
KEY = 'interaction_preparation'
FULL = 'Every PC box is full and no spare duplicate can be safely released to make room for this trade'
# Field moves the policy withdraws a partner for, cheapest to lose first: Whirlpool, Surf, Waterfall.
RECOVERABLE = (250, 57, 127)
# Field moves a party member is kept for. A dark cave is walkable without Flash.
KEPT = FIELD_MOVES - {148}
# Game frames on one spot, with the same party and boxes, after which a preparation gives up. An ordinary
# PC pause takes up to about 2,000.
STILL_FRAMES = 3600
# Looks for a Pokémon Center before a preparation gives up. About 1 look in 500 on an open route finds no way, and the
# next one does.
CENTER_LOOKS = 20


def only(party, index):
    """The kept field moves only this party member knows."""
    others = {move for other, mate in enumerate(party) if other != index for move in getattr(mate, 'moves', ())}
    return KEPT.intersection(getattr(party[index], 'moves', ())) - others


def reserves(party):
    """Party slots an automatic trade may deposit, never the lead or the only user of a kept field move.

    When no one else may go, a holder of only RECOVERABLE moves may wait in the PC.
    """
    found = [index for index in range(1, len(party)) if not only(party, index)]
    return found or [index for index in range(1, len(party)) if only(party, index) <= set(RECOVERABLE)]


def cost(party, index):
    """How late a reserve goes to the PC, lowest first."""
    return max((RECOVERABLE.index(move) + 1 for move in only(party, index)), default=0)


def answering(snapshot, preferences, key):
    """Every party and box Pokémon a trade key names, party first, as (location, slot, mon, listed row)."""
    payload = apply({'party': [mon_view(mon, egg_view=True) for mon in snapshot.party],
                     'storage': {'pokemon': [mon_view(mon, egg_view=True) for mon in snapshot.stored]}}, preferences)
    matches = [('party', index, mon, row) for index, (mon, row) in enumerate(zip(snapshot.party, payload['party']))
               if answers(row, key)]
    matches += [('box', mon.position, mon, row) for mon, row in zip(snapshot.stored, payload['storage']['pokemon'])
                if answers(row, key)]
    return matches


def selected(snapshot, preferences, key, copies=None, slot=None):
    """The Pokémon a trade key names, as (location, slot, mon). ``copies`` and ``slot`` are only_match's."""
    return only_match(answering(snapshot, preferences, key if slot is None else tagged(key)), key, copies, slot,
                      unclear='The selected individual is missing or ambiguous')[:3]


def begin(emu, key, tid, *, time_capsule=False, manual=False, protect=(), wished=()):
    """Start walking to the Cable Club."""
    saved = emu.store.get(KEY)
    if saved and saved['id'] == tid:
        if saved.get('trade_key') != key:
            raise ValueError('The preparation ID already names another Pokémon')
        if saved.get('phase') == 'travelling' and emu.preparation is None:
            raise ValueError('Trade preparation was interrupted. Release the reservation and retry')
        return saved
    if emu.store.get('trade_hold') or saved and saved.get('phase') not in ('failed', 'cancelled'):
        raise ValueError('Another exchange reserves this adventure')
    if emu.paused or emu.manual_mode:
        raise ValueError('Resume autonomous play before preparing a trade')
    snapshot = read_snapshot(emu.pb.memory, emu.data, emu.frame)
    # A manual trade is the owner's own choice, so trade preferences and party protection do not apply.
    preferences = {} if manual else emu.store.trade_preferences()
    location, slot, mon = selected(snapshot, preferences, key)
    if location != 'box' and not manual:
        raise ValueError('Choose a boxed offer. Active party members are protected')
    if time_capsule:
        from .timecapsule import compatible, unlocked
        if not unlocked(snapshot, Memory(emu.pb.memory, emu.data)):
            raise ValueError('The Time Capsule opens the day after meeting Bill')
        if not compatible(mon, emu.data):
            raise ValueError('The selected Pokémon cannot enter the Time Capsule')
    state = {'id': tid, 'trade_key': key, 'phase': 'travelling', 'started_frame': emu.frame,
             'party_slot': None, 'time_capsule': time_capsule}
    if manual:
        state['manual'] = True
    if location == 'party' and stamped(key):
        state['slot'] = slot
    # What the PC must keep if it has to release one to make room.
    state['protect'] = sorted({key, *protect})
    state['wished'] = sorted(set(wished))
    # A copy of a set of twins that leaves or arrives on the way fails the preparation.
    state['copies'] = len(answering(snapshot, preferences, key))
    if time_capsule:
        state['original_party'] = [team_key(mon) for mon in snapshot.party]
    emu.store.set(KEY, state)
    emu.preparation = Preparation(emu, state)
    return state


def nearest_center(nav, data, snapshot):
    """The map and the PC square of the nearest Pokémon Center the player can reach, or None."""
    choices = []
    for mid, entry in data.maps.items():
        if entry['constant'].endswith('POKECENTER_1F'):
            computers = [(i % entry['width'], i // entry['width'] + 1)
                         for i, tile in enumerate(entry['collision']) if tile == 0x93]
            route = computers and nav.regions.route(snapshot, mid, computers, cut=bool(snapshot.badges & 2),
                                                    surf=can_surf(snapshot))
            if computers and route is not None:
                choices.append((len(route), mid, computers[0]))
    return min(choices)[1:] if choices else None


def stranded(party, slot):
    """Whether depositing ``slot`` leaves no party Pokémon able to battle, which Gen II refuses."""
    return not any(mon.hp and not mon.egg for i, mon in enumerate(party) if i != slot)


def leaving(snapshot, mem, screen):
    """The button that closes an open menu or text, or None on a clear screen."""
    if screen in BACKABLE:
        return 'b'
    if '┌' not in snapshot.tiles[12] and not mem.byte('wScriptRunning'):
        return None
    # The start menu and the Pack run as scripts and read as unknown while they open. A there would open the Pack
    # again and again.
    return 'b' if screen == 'unknown' else 'a'


class Preparation:
    def __init__(self, emu, state):
        self.emu, self.state = emu, state
        self.menu = None
        self.center, self.searched = None, 0
        self.claimed = False
        self.released, self.value = None, ''
        # The spares the plan kept while their release was open (ledger.member). A release moves every later row
        # of its box, so no slot is kept.
        self.refused = []
        self.reviving = False
        # (state of the last progress, its frame).
        self.still = None

    def step(self, snapshot):
        if not self.claimed:
            # A policy menu left half finished would resume later with stale party slots. A release or an
            # in-game trade backs out here first, since the talk presses below could answer YES.
            policy = self.emu.policy
            drop_menu(policy)
            self.menu, policy.menu = policy.menu, None
            self.claimed = True
        try:
            return self.advance(snapshot)
        except (ValueError, StopIteration) as error:
            # Without this a failed preparation leaves the run paused with nothing to resume it.
            self.state.update(phase='failed', error=str(error) or 'No safe PC storage operation is available')
            self.emu.store.set(KEY, self.state)
            self.hand_back()
            self.emu.policy.on_restore()
            return Action(None, 0, 1)

    def hand_back(self):
        """End the preparation. The policy backs out a release that is still open."""
        menu, self.menu = self.menu, None
        if gives_up(menu):
            self.emu.policy.menu = menu
            drop_menu(self.emu.policy)
        self.emu.preparation = None

    def make_way(self, snapshot, traded):
        """A menu that gives the next party member the Time Capsule refuses a place in the PC. With every box full and a
        party slot free, a boxed Pokémon it accepts comes along, ``traded`` first, and leaves its place to that member."""
        from .release import free_box
        from .timecapsule import compatible
        if len(snapshot.party) == 6 or free_box(snapshot) is not None:
            return self.make_room(snapshot)
        # A twin of the traded one or of a team member would be taken for it later.
        named = {team_key(traded), *self.state.get('original_party', ())}
        guests = [mon for mon in snapshot.stored if mon is traded
                  or compatible(mon, self.emu.data) and team_key(mon) not in named]
        guest = min(guests, key=lambda mon: (mon is not traded, mon.box != snapshot.active_box), default=None)
        if guest is None:
            return self.make_room(snapshot)
        if guest.box != snapshot.active_box:
            return ChangeBox(guest.box)
        return Storage('WITHDRAW', guest.position, len(snapshot.party))

    def make_room(self, snapshot):
        """A menu that opens a box with a free slot, or releases one safe spare when every box is full."""
        from .ledger import release_task
        from .release import free_box, may_release
        box = free_box(snapshot)
        if box is not None:
            return ChangeBox(box)
        spare = self.emu.policy.trade_spare(snapshot, self.state.get('protect', ()), self.state.get('wished', ()), self.refused)
        if spare is None or not may_release(self.emu.policy, snapshot, spare.box, spare.position):
            raise ValueError(FULL)
        if spare.box == snapshot.active_box:
            self.released = spare
            value = getattr(self.emu, '_pc_value_text', None)
            self.value = value(snapshot, spare) if value else ''
        return release_task(snapshot, spare)

    def announce(self, snapshot):
        """Log the spare the PC let go once it has left its box."""
        spare, self.released = self.released, None
        if spare is None or any(mon.box == spare.box and mon.position == spare.position
                                and [mon.species, mon.trainer_id, mon.dvs] == [spare.species, spare.trainer_id, spare.dvs]
                                for mon in snapshot.stored):
            return
        name = self.emu.data.species.get(spare.species, {}).get('name', f'#{spare.species}')
        title = f'Released {spare.nick or name} ({name} Lv {spare.level}) to make room for a trade'
        body = f'Every PC box was full, so a spare {name} was let go to make room for a trade.'
        body += f' PC value: {self.value}.' if self.value else ''
        released = self.state.setdefault('released', [])
        released.append({'species': spare.species, 'level': spare.level, 'nick': spare.nick, 'box': spare.box,
                         'position': spare.position, 'trainer_id': spare.trainer_id, 'dvs': list(spare.dvs)})
        self.emu.store.set(KEY, self.state)
        log = getattr(self.emu, '_event', None)
        if log is not None:
            from .emulator import Event
            log(Event('release', title, body, priority=3, species=spare.species), snapshot)

    def kept_take(self, snapshot, slot):
        """A menu that takes an item the save must keep (ledger.kept_item) off the party Pokémon that goes into
        the exchange, or None.

        A Cable Club trade spends the item its species evolves by, so that one stays on. The Time Capsule
        spends nothing.
        """
        from ..runtime.ledger import pokemon_key
        from .ledger import fits, kept_item
        data, mon = self.emu.data, snapshot.party[slot]
        item = kept_item(data, snapshot, mon, trade=not self.state.get('time_capsule'))
        if item is None:
            return None
        # trading.offers must check the same room before it calls a boxed offer Time Capsule compatible.
        if not fits(data, snapshot, item):
            raise ValueError('A Pokémon in this exchange holds an item the adventure keeps, and the bag has no room '
                             'to take it off')
        return Take(slot, pokemon_key(mon))

    def walk(self, snapshot, path):
        """The next press along ``path``.

        A long walk first registers the Bicycle with a policy menu task. Preparation clears the policy's menu
        on every step, so it runs that task as its own.
        """
        policy = self.emu.policy
        action = policy.walk(snapshot, self.emu.pb.memory, path)
        if policy.menu is not None:
            self.menu, policy.menu = policy.menu, None
        return action

    def heal(self, snapshot, mem):
        """Walk to the nurse and talk to her until the party is healed, or None when no nurse is offered."""
        policy, data = self.emu.policy, self.emu.data
        goal, _ = policy.heal.offer(policy, snapshot)
        if goal is None:
            return None
        surf = any(57 in member.moves for member in snapshot.party) and bool(snapshot.badges & 8)
        path = policy.nav.toward(snapshot, data.map_ids[goal.map_name], [(goal.x, goal.y)], self.emu.pb.memory, surf=surf)
        policy.mode = 'Heal the party before the Cable Club exchange'
        if path:
            return self.walk(snapshot, path)
        if path is None:
            return Action(None, 0, 24)
        return Action('up' if mem.byte('wPlayerDirection') & 12 != 4 else 'a', 8, 32)

    def revive(self, snapshot, mem):
        self.reviving = True
        action = self.heal(snapshot, mem)
        if action is None:
            raise ValueError('The party needs a Pokémon Center before link preparation')
        return action

    def check_still(self, snapshot):
        """Give up after STILL_FRAMES with nothing changed."""
        emu = self.emu
        # The screen is left out because a loop through menus changes it on every press.
        here = (snapshot.map, snapshot.x, snapshot.y, tuple(snapshot.box_counts), snapshot.active_box,
                tuple((member.species, member.hp, member.status) for member in snapshot.party))
        if self.still is None or self.still[0] != here:
            self.still = (here, emu.frame)
        elif emu.frame - self.still[1] > STILL_FRAMES:
            log.warning('A trade preparation stopped on map %s at %s, %s, screen %s, step %s', snapshot.map, snapshot.x,
                        snapshot.y, current_screen(emu.pb.memory, emu.data.game),
                        type(self.menu).__name__ if self.menu else 'walk')
            raise ValueError('Cable Club preparation stopped making progress')

    def advance(self, snapshot):
        emu, state = self.emu, self.state
        # Game frames, so a slow pace or a replay never changes when the budget runs out.
        if emu.frame - state['started_frame'] > PREPARATION_FRAMES:
            raise ValueError('The trainer did not reach the Cable Club before the preparation deadline')
        policy, data = emu.policy, emu.data
        mem = Memory(emu.pb.memory, data)
        mem.sp = sp = stack_pointer(emu.pb)

        def decide():
            return policy.step(PolicyContext(snapshot, emu.play_clock.frames, emu.pb.memory, sp))[0]

        if snapshot.in_battle or policy.in_league(snapshot):
            self.still = None
            return decide()
        # A battle shortcut left in place would resume after an abort, wait on the open PC and freeze the screen.
        policy.menu = None
        update_world(policy.nav.regions, snapshot)
        # A reset back to the opening reads map 0, which has no layout. The policy presses through it.
        if snapshot.map not in data.maps:
            self.still = None
            return decide()
        self.check_still(snapshot)
        policy.nav.regions.observe(snapshot.map, policy.nav.collision(snapshot, emu.pb.memory))
        policy.nav.observe(snapshot)
        if asks_to_give_up(self.menu, snapshot):
            return Action('b', 8, 32)
        if self.menu:
            if isinstance(self.menu, Release) and self.menu.giving_up(snapshot):
                # The policy does not plan during a preparation, so its plan is asked before every press that
                # could let the spare go, and its writes are undone.
                from .collection import undone
                from .release import may_release, note_let_go
                with undone(policy):
                    policy.memory, policy.clock, policy.ballot = emu.pb.memory, emu.play_clock.frames, None
                    policy.journey(snapshot, mem)
                    allowed = may_release(policy, snapshot, self.menu.box, self.menu.position)
                if not allowed:
                    self.refused.append(self.menu.member)
                    self.menu.back_out()
                note_let_go(policy, snapshot, self.menu)
            button = self.menu.step(snapshot, mem)
            if button:
                return Action(None, 0, 24) if button == 'wait' else Action(button, 8, 28)
            menu, self.menu = self.menu, None
            self.announce(snapshot)
            if isinstance(menu, Remedy) and not menu.finished(snapshot):
                policy.block(menu, snapshot.active_box)
            # A deposit ahead of a copy followed by its party slot moves that copy up one slot.
            if (isinstance(menu, Storage) and menu.operation == 'DEPOSIT' and len(snapshot.party) < menu.initial_count
                    and state.get('slot') is not None and menu.slot < state['slot']):
                state['slot'] -= 1
                emu.store.set(KEY, state)
        if 'TURN OFF' in snapshot.text:
            return Action('b', 8, 32)
        if 'CHANGE BOX' in snapshot.text or 'Choose a' in snapshot.text or 'CANCEL' in snapshot.text:
            return Action('b', 8, 32)
        button = leaving(snapshot, mem, current_screen(emu.pb.memory, data.game))
        if button:
            return Action(button, 8, 32)
        if any(member.status for member in snapshot.party if not member.egg):
            # The heal check skips a status the bag cures (ledger.cured), so the cure comes first.
            if policy.field_cure(snapshot):
                self.menu, policy.menu = policy.menu, None
                return Action(None, 0, 24)
            # A status keeps nobody from the Cable Club, so with no nurse offered the walk goes on.
            action = self.heal(snapshot, mem)
            if action is not None:
                return action
        if self.reviving:
            if any(not member.hp for member in snapshot.party if not member.egg):
                return self.revive(snapshot, mem)
            # The nurse can be in another town, past ledges that never lead back to the old PC.
            self.reviving, self.center = False, None
        location, slot, mon = selected(snapshot, {} if state.get('manual') else emu.store.trade_preferences(),
                                       state['trade_key'], state.get('copies'), state.get('slot'))
        if location == 'party' and stamped(state['trade_key']) and state.get('slot') is None:
            # The stamped fields change on the way, so the trade follows its slot from here.
            state['slot'] = slot
            emu.store.set(KEY, state)
        from .timecapsule import compatible
        incompatible = next((i for i, member in enumerate(snapshot.party) if not compatible(member, data)), None)
        needs_storage = location != 'party' or state.get('time_capsule') and incompatible is not None
        take = self.kept_take(snapshot, slot) if location == 'party' else None
        if take is not None:
            self.menu = take
            return Action(None, 0, 24)
        if location == 'party' and not state.get('time_capsule'):
            from .cable_verification import available_trade_item
            held = {member.species for member in [*snapshot.party, *snapshot.stored] if not member.egg}
            item = available_trade_item(data, mon.species, mon.held_item, dict(snapshot.items),
                                        replace_held=state.get('replace_held', False), held_species=held)
            if item:
                self.menu = Give(item, slot)
                return Action(None, 0, 24)
        surf = can_surf(snapshot)
        if needs_storage and snapshot.map == data.map_ids['POKECENTER_2F']:
            path = policy.nav.toward(snapshot, snapshot.map, [(0, 7)], emu.pb.memory, surf=surf)
            policy.mode = 'Return downstairs for the next boxed exchange'
            return self.walk(snapshot, path) if path else Action(None, 0, 24)
        if not needs_storage:
            target, point = data.map_ids['POKECENTER_2F'], (3, 4)
        else:
            if self.center is None:
                self.center = nearest_center(policy.nav, data, snapshot)
                if self.center is None:
                    self.searched += 1
                    if self.searched >= CENTER_LOOKS:
                        raise ValueError('No reachable Pokémon Center for this offer')
                    return Action(None, 0, 24)
            target, point = self.center
        path = policy.nav.toward(snapshot, target, [point], emu.pb.memory, surf=surf)
        policy.mode = 'Prepare the Cable Club exchange'
        if path:
            return self.walk(snapshot, path)
        if path is None:
            return Action(None, 0, 24)
        if not needs_storage:
            state.update(phase='ready', party_slot=slot)
            emu.snapshot = snapshot
            if state.get('original_party'):
                policy.collection['time_capsule_restore'] = state['original_party']
            source = emu._autosave(trade_prepare=True)
            if source is None:
                raise ValueError('Cannot checkpoint the prepared adventure')
            emu.store.set('trade_hold', {'id': state['id'], 'source': source.name, 'phase': 'prepared'})
            emu.store.set(KEY, state)
            emu.paused = True
            return Action(None, 0, 0)
        if mem.byte('wPlayerDirection') & 12 != 4:
            return Action('up', 8, 16)
        if state.get('time_capsule') and incompatible is not None and len(snapshot.party) > 1:
            if stranded(snapshot.party, incompatible):
                # The game would refuse the deposit, and the PC would open and close forever.
                return self.revive(snapshot, mem)
            if snapshot.box_counts[snapshot.active_box] >= 20:
                self.menu = self.make_way(snapshot, mon)
            else:
                self.menu = Storage('DEPOSIT', incompatible, len(snapshot.party))
        elif len(snapshot.party) == 6:
            if snapshot.box_counts[snapshot.active_box] >= 20:
                self.menu = self.make_room(snapshot)
            else:
                candidates = reserves(snapshot.party)
                if not candidates and state.get('manual'):
                    candidates = list(range(1, len(snapshot.party)))
                if not candidates:
                    raise ValueError('The party has no safe reserve to deposit for this exchange')
                if all(stranded(snapshot.party, i) for i in candidates):
                    return self.revive(snapshot, mem)
                candidates = [i for i in candidates if not stranded(snapshot.party, i)]
                # An egg only hatches in the party, so it goes to the PC last.
                from .breeding import carried
                self.menu = Storage('DEPOSIT', min(candidates, key=lambda i: (
                    cost(snapshot.party, i), carried(self.emu.policy, snapshot, snapshot.party[i]),
                    snapshot.party[i].egg, snapshot.party[i].level)), 6)
        elif mon.box != snapshot.active_box:
            self.menu = ChangeBox(mon.box)
        else:
            self.menu = Storage('WITHDRAW', slot, len(snapshot.party))
        return Action('a', 8, 32)
