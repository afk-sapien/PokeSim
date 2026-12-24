"""Prepare a boxed Gen II offer with ordinary travel and PC controls."""
from ..trade import PREPARATION_FRAMES
from ..trade.preferences import TWIN, answers, apply, stamped, tagged
from .teams import key as team_key
from ..planning.ledger import FIELD_MOVES
from ..runtime.policy import Action, PolicyContext, stack_pointer
from .menus import ChangeBox, Give, Release, Remedy, Storage, Take, asks_to_give_up, drop_menu, gives_up
from pokecore.gen2.ram import Memory, read_snapshot
from pokecore.shortcuts import current_screen
from pokecore.shortcuts.machine import BACKABLE
from .views import mon_view
from .world import update as update_world

KEY = 'interaction_preparation'
FULL = 'Every PC box is full and no spare duplicate can be safely released to make room for this trade'
# Field moves the game withdraws a partner for from the PC, cheapest to lose first: Whirlpool, Surf, Waterfall.
RECOVERABLE = (250, 57, 127)
# Field moves a party member is kept for. Flash only lights a dark cave, which is walkable without it, so
# its only holder may go to the PC like any reserve.
KEPT = FIELD_MOVES - {148}
# Game frames on one spot, with the same party and boxes, after which a preparation has stopped making
# progress. The longest such pause in 60 traced preparations that reached the Cable Club was 2,056
# frames, at a PC. Gen I gives up after the same minute.
STILL_FRAMES = 3600


def only(party, index):
    """The kept field moves no other party member knows."""
    others = {move for other, mate in enumerate(party) if other != index for move in getattr(mate, 'moves', ())}
    return KEPT.intersection(getattr(party[index], 'moves', ())) - others


def reserves(party):
    """Party slots an automatic trade may deposit, never the lead or the party's only user of a kept field move.

    A party of sole field-move users had no one to deposit, so every boxed offer into it failed. When no
    one else may go, a holder of only Whirlpool, Surf or Waterfall may wait in the PC, because the game
    withdraws a partner for those moves. Cut, Strength and Fly holders always stay.
    """
    found = [index for index in range(1, len(party)) if not only(party, index)]
    return found or [index for index in range(1, len(party)) if only(party, index) <= set(RECOVERABLE)]


def cost(party, index):
    """How late a reserve goes to the PC. A reserve with no sole field move goes first."""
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
    """The slot of the Pokémon a trade key names, a party copy first, as (location, slot, mon).

    Interchangeable twins share a twin key, so any of them may go. ``copies`` is how many answered when
    the preparation began, so a copy that left or arrived on the way fails it. ``slot`` is the party slot
    a copy picked by a stamped key was held in. Its friendship and held item change on the way, so that
    slot must still hold a copy with its family key and nickname.
    """
    if slot is not None:
        matches = [match for match in answering(snapshot, preferences, tagged(key)) if match[:2] == ('party', slot)]
        if not matches:
            raise ValueError('The selected Pokémon left its party slot')
    else:
        matches = answering(snapshot, preferences, key)
    twins = isinstance(key, str) and TWIN in key
    # A key from before a twin was stamped names copies that are no longer interchangeable.
    if (not matches or len(matches) > 1 and (not twins or any(row['trade_ambiguous'] or row['trade_key'] != key
                                                              for *_, row in matches))
            or slot is None and copies is not None and len(matches) != copies or matches[0][2].egg):
        raise ValueError('The selected individual is missing or ambiguous')
    if matches[0][3]['trade_locked']:
        raise ValueError('The selected Pokémon is protected or withdrawn')
    return matches[0][:3]


def begin(emu, key, tid, *, time_capsule=False, manual=False, session=False, protect=(), wished=()):
    """Start walking to the Cable Club. A session (key None) brings the party as it is."""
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
    if session:
        if key is not None or time_capsule:
            raise ValueError('A Cable Club session brings the whole party and no selected Pokémon')
        picked = None
    else:
        picked = selected(snapshot, preferences, key)
        if picked[0] != 'box' and not manual:
            raise ValueError('Choose a boxed offer. Active party members are protected')
    if time_capsule:
        from .timecapsule import compatible, unlocked
        if not unlocked(snapshot, Memory(emu.pb.memory, emu.data)):
            raise ValueError('The Time Capsule opens the day after meeting Bill')
        if not compatible(picked[2], emu.data):
            raise ValueError('The selected Pokémon cannot enter the Time Capsule')
    state = {'id': tid, 'trade_key': key, 'phase': 'travelling', 'started_frame': emu.frame,
             'party_slot': None, 'time_capsule': time_capsule}
    if manual:
        state['manual'] = True
    if picked and picked[0] == 'party' and stamped(key):
        state['slot'] = picked[1]
    if session:
        state['session'] = True
    # Hand-picked Pokémon and wished species the PC must keep if it has to release one to make room.
    state['protect'] = sorted({key, *protect} - {None})
    state['wished'] = sorted(set(wished))
    if key is not None:
        # A copy of a set of twins that leaves or arrives on the way fails the preparation.
        state['copies'] = len(answering(snapshot, preferences, key))
    if time_capsule:
        state['original_party'] = [team_key(mon) for mon in snapshot.party]
    emu.store.set(KEY, state)
    emu.preparation = Preparation(emu, state)
    return state


def stranded(party, slot):
    """Whether depositing ``slot`` leaves no party Pokémon able to battle, which Gen II refuses."""
    return not any(mon.hp and not mon.egg for i, mon in enumerate(party) if i != slot)


class Preparation:
    def __init__(self, emu, state):
        self.emu, self.state = emu, state
        self.menu = None
        self.center = None
        self.claimed = False
        self.released = None
        # The spares the plan kept while their release was open (ledger.member). Named by who they are, since a
        # release moves every later row of its box.
        self.refused = []
        self.reviving = False
        # Where the preparation last made progress, and the frame it got there.
        self.still = None

    def step(self, snapshot):
        if not self.claimed:
            # Preparation owns the screen and the party until it hands the adventure back. A
            # policy menu left half finished here would resume later with stale party slots.
            # A release or an in-game trade backs out here first, since the talk presses below could answer YES.
            policy = self.emu.policy
            drop_menu(policy)
            self.menu, policy.menu = policy.menu, None
            self.claimed = True
        try:
            return self.advance(snapshot)
        except (ValueError, StopIteration) as error:
            # Give the adventure back to the policy, as Gen 1 does, so a failed
            # preparation never leaves the run paused with nothing to resume it.
            self.state.update(phase='failed', error=str(error) or 'No safe PC storage operation is available')
            self.emu.store.set(KEY, self.state)
            self.hand_back()
            self.emu.policy.on_restore()
            return Action(None, 0, 1)

    def hand_back(self):
        """End the preparation. The policy takes over a release that is still open and backs it out."""
        menu, self.menu = self.menu, None
        if gives_up(menu):
            self.emu.policy.menu = menu
            drop_menu(self.emu.policy)
        self.emu.preparation = None

    def make_room(self, snapshot):
        """A menu that opens a box with a free slot, or releases one safe spare when every box is full."""
        box = next((i for i, count in enumerate(snapshot.box_counts) if count < 20), None)
        if box is not None:
            return ChangeBox(box)
        from .ledger import member
        from .release import may_release
        spare = self.emu.policy.trade_spare(snapshot, self.state.get('protect', ()), self.state.get('wished', ()), self.refused)
        if spare is None or not may_release(self.emu.policy, snapshot, spare.box, spare.position):
            raise ValueError(FULL)
        if spare.box != snapshot.active_box:
            return ChangeBox(spare.box)
        self.released = spare
        return Release(spare.box, spare.position, member(spare))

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
        released = self.state.setdefault('released', [])
        released.append({'species': spare.species, 'level': spare.level, 'nick': spare.nick, 'box': spare.box,
                         'position': spare.position, 'trainer_id': spare.trainer_id, 'dvs': list(spare.dvs)})
        self.emu.store.set(KEY, self.state)
        log = getattr(self.emu, '_event', None)
        if log is not None:
            from .emulator import Event
            log(Event('release', title, body, priority=3, species=spare.species), snapshot)

    def kept_take(self, snapshot, leaving):
        """A menu that takes off an item the save must keep (ledger.kept_item) from the first party slot in
        ``leaving`` that holds one, or None.

        ``leaving`` lists the party slots that go into the exchange: the selected one, or the whole party for
        a session. Every trade, automatic or the owner's own, takes the item off and goes on. A Cable Club
        trade spends the item its species evolves by, so that one stays on. The Time Capsule spends nothing.
        """
        from ..runtime.ledger import pokemon_key
        from .ledger import fits, kept_item
        data = self.emu.data
        group = [snapshot.party[slot] for slot in leaving]
        for slot in leaving:
            mon = snapshot.party[slot]
            item = kept_item(data, snapshot, mon, trade=not self.state.get('time_capsule'), group=group)
            if item is None:
                continue
            # trading.offers reads the same room before it calls a boxed offer Time Capsule compatible.
            if not fits(data, snapshot, item):
                raise ValueError('A Pokémon in this exchange holds an item the adventure keeps, and the bag has no room '
                                 'to take it off')
            return Take(slot, pokemon_key(mon))
        return None

    def walk(self, snapshot, path):
        """The next press along ``path``.

        A walk long enough to ride first registers the Bicycle to SELECT with a menu task of the policy's.
        Preparation clears the policy's menu on every step, so it runs that task as its own. A Silver trade
        with the Bicycle not yet registered otherwise waited in place until the deadline.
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
        """The walk to the nurse for a party the next deposit would leave with nobody able to battle."""
        self.reviving = True
        action = self.heal(snapshot, mem)
        if action is None:
            raise ValueError('The party needs a Pokémon Center before link preparation')
        return action

    def advance(self, snapshot):
        emu, state = self.emu, self.state
        # The budget is game frames only, so a slow pace or a replay never changes when it runs out.
        if emu.frame - state['started_frame'] > PREPARATION_FRAMES:
            raise ValueError('The trainer did not reach the Cable Club before the preparation deadline')
        policy, data = emu.policy, emu.data
        mem = Memory(emu.pb.memory, data)
        mem.sp = sp = stack_pointer(emu.pb)

        def decide():
            return policy.step(PolicyContext(snapshot, emu.play_clock.frames, emu.pb.memory, sp))[0]

        if snapshot.in_battle or policy.in_league(snapshot):
            # The policy plays these, so the minute on one spot starts again after them.
            self.still = None
            return decide()
        # A battle shortcut the policy started during that battle is never stepped again here.
        # Left in place, it would resume after an abort, wait on the open PC and freeze the screen.
        policy.menu = None
        update_world(policy.nav.regions, snapshot)
        # A reset back to the opening reads map 0, which has no layout. Looking up its collision
        # crashed a live Crystal run during a Cable Club walk. The policy presses through the opening.
        if snapshot.map not in data.maps:
            self.still = None
            return decide()
        # A preparation pressing A in the Pack stood on one spot until the deadline. The screen is left out
        # because a loop through menus changes it on every press.
        here = (snapshot.map, snapshot.x, snapshot.y, tuple(snapshot.box_counts), snapshot.active_box,
                tuple((member.species, member.hp, member.status) for member in snapshot.party))
        if self.still is None or self.still[0] != here:
            self.still = (here, emu.frame)
        elif emu.frame - self.still[1] > STILL_FRAMES:
            raise ValueError('Cable Club preparation stopped making progress')
        policy.nav.regions.observe(snapshot.map, policy.nav.collision(snapshot, emu.pb.memory))
        policy.nav.observe(snapshot)
        if asks_to_give_up(self.menu, snapshot):
            return Action('b', 8, 32)
        if self.menu:
            if isinstance(self.menu, Release) and self.menu.giving_up(snapshot):
                # The policy does not plan during a preparation, so the plan is asked here before every press
                # that could let the spare go. No decision follows from it, so nothing it writes stays.
                from .collection import undone
                from .release import may_release
                with undone(policy):
                    policy.memory, policy.clock, policy.ballot = emu.pb.memory, emu.play_clock.frames, None
                    policy.journey(snapshot, mem)
                    allowed = may_release(policy, snapshot, self.menu.box, self.menu.position)
                if not allowed:
                    self.refused.append(self.menu.member)
                    self.menu.back_out()
            button = self.menu.step(snapshot, mem)
            if button:
                return Action(None, 0, 24) if button == 'wait' else Action(button, 8, 28)
            menu, self.menu = self.menu, None
            self.announce(snapshot)
            if isinstance(menu, Remedy) and not menu.finished(snapshot):
                # The game refused the cure, so the walk goes on instead of asking again.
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
        # A menu left open when the trade began is closed before the walk. A live Silver trade began on the
        # start menu the policy opened to Fly, and a Crystal one in the Pack on a key item. Both run as
        # scripts, so the A below only cycled them until the deadline.
        if current_screen(emu.pb.memory, data.game) in BACKABLE:
            return Action('b', 8, 32)
        if '┌' in snapshot.tiles[12] or mem.byte('wScriptRunning'):
            return Action('a', 8, 32)
        if any(member.status for member in snapshot.party if not member.egg):
            # The heal check leaves out a status the bag cures (ledger.cured), so the cure comes first.
            if policy.field_cure(snapshot):
                self.menu, policy.menu = policy.menu, None
                return Action(None, 0, 24)
            # A status keeps nobody from the Cable Club, so with no nurse offered the walk goes on.
            action = self.heal(snapshot, mem)
            if action is not None:
                return action
        if self.reviving:
            # Once a deposit was found to strand the party, the walk to the nurse continues away
            # from the PC until every fainted Pokémon is revived.
            if any(not member.hp for member in snapshot.party if not member.egg):
                return self.revive(snapshot, mem)
            # The nurse can be in another town, past ledges that never lead back to the old PC.
            self.reviving, self.center = False, None
        if state.get('session'):
            location, slot, mon, incompatible, needs_storage = 'party', 0, None, None, False
        else:
            location, slot, mon = selected(snapshot, {} if state.get('manual') else emu.store.trade_preferences(),
                                           state['trade_key'], state.get('copies'), state.get('slot'))
            if location == 'party' and stamped(state['trade_key']) and state.get('slot') is None:
                # Its friendship and held item change on the way, so the trade follows its slot from here.
                state['slot'] = slot
                emu.store.set(KEY, state)
            from .timecapsule import compatible
            incompatible = next((i for i, member in enumerate(snapshot.party) if not compatible(member, data)), None)
            needs_storage = location != 'party' or state.get('time_capsule') and incompatible is not None
        take = self.kept_take(snapshot, range(len(snapshot.party)) if state.get('session')
                              else [slot] if location == 'party' and mon is not None else [])
        if take is not None:
            self.menu = take
            return Action(None, 0, 24)
        if location == 'party' and not state.get('time_capsule') and mon is not None:
            from .cable_verification import available_trade_item
            held = {member.species for member in [*snapshot.party, *snapshot.stored] if not member.egg}
            item = available_trade_item(data, mon.species, mon.held_item, dict(snapshot.items),
                                        replace_held=state.get('replace_held', False), held_species=held)
            if item:
                self.menu = Give(item, slot)
                return Action(None, 0, 24)
        surf = any(57 in mon.moves for mon in snapshot.party) and bool(snapshot.badges & 8)
        if needs_storage and snapshot.map == data.map_ids['POKECENTER_2F']:
            path = policy.nav.toward(snapshot, snapshot.map, [(0, 7)], emu.pb.memory, surf=surf)
            policy.mode = 'Return downstairs for the next boxed exchange'
            return self.walk(snapshot, path) if path else Action(None, 0, 24)
        if not needs_storage:
            target, point = data.map_ids['POKECENTER_2F'], (3, 4)
        else:
            if self.center is None:
                choices = []
                for mid, entry in data.maps.items():
                    if entry['constant'].endswith('POKECENTER_1F'):
                        computers = [(i % entry['width'], i // entry['width'] + 1)
                                     for i, tile in enumerate(entry['collision']) if tile == 0x93]
                        if not computers:
                            continue
                        route = policy.nav.regions.route(snapshot, mid, computers, cut=bool(snapshot.badges & 2), surf=surf)
                        if route is not None:
                            choices.append((len(route), mid, computers[0]))
                if not choices:
                    raise ValueError('No reachable Pokémon Center for this offer')
                self.center = min(choices)[1:]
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
                # The game refuses to deposit the last Pokémon that can battle, and the PC would
                # open and close forever. A nurse revives the fainted ones first.
                return self.revive(snapshot, mem)
            if snapshot.box_counts[snapshot.active_box] >= 20:
                self.menu = self.make_room(snapshot)
            else:
                self.menu = Storage('DEPOSIT', incompatible, len(snapshot.party))
        elif len(snapshot.party) == 6:
            if snapshot.box_counts[snapshot.active_box] >= 20:
                self.menu = self.make_room(snapshot)
            else:
                candidates = reserves(snapshot.party)
                if not candidates and state.get('manual'):
                    # A manual trade may send any reserve except the lead to the PC.
                    candidates = list(range(1, len(snapshot.party)))
                if not candidates:
                    raise ValueError('The party has no safe reserve to deposit for this exchange')
                if all(stranded(snapshot.party, i) for i in candidates):
                    return self.revive(snapshot, mem)
                candidates = [i for i in candidates if not stranded(snapshot.party, i)]
                # An egg only hatches in the party, so it goes to the PC last, after any other egg if it was
                # brought out to hatch. A sole Whirlpool holder goes before Surf, and Surf before Waterfall.
                from .breeding import carried
                self.menu = Storage('DEPOSIT', min(candidates, key=lambda i: (
                    cost(snapshot.party, i), carried(self.emu.policy, snapshot, snapshot.party[i]),
                    snapshot.party[i].egg, snapshot.party[i].level)), 6)
        elif mon.box != snapshot.active_box:
            self.menu = ChangeBox(mon.box)
        else:
            self.menu = Storage('WITHDRAW', slot, len(snapshot.party))
        return Action('a', 8, 32)
