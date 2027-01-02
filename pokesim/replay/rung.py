"""Play one ladder rung or checkpoint headless and audit where its frames go.

The policy modules load inside ``run_one``, after ``randomize`` or ``prepare`` has set the environment,
since Gen I modules read their tables at import time.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
from itertools import permutations
import json
import os
from pathlib import Path
import re
import statistics
import sys

from pokecore.gen1 import H_RANDOM_ADD, H_RANDOM_SUB
from pokesim.planning import rotation as turns
from pokesim.stalls import GATE_QUIET as GATE_QUIET

# hRandomAdd and hRandomSub in pret/pokered, which Yellow keeps. Gold, Silver and Crystal read theirs from the symbols.
GEN1_RANDOM = (H_RANDOM_ADD, H_RANDOM_SUB)
DIVIDER = 0xFF04  # Any write restarts the divider at zero.
VBLANK = 0x0040  # The VBlank interrupt vector, the same in all six games.
HUNTS = frozenset({'collection_hunt', 'collection_fish', 'collection_field', 'collect_hunt'})
TRAINING = frozenset({'collection_train', 'collect_train'})
# The reason a Red, Blue or Yellow hunt gives for its trip, and the hunt kind it stands for.
GEN1_PURPOSES = {'a partner another adventure needs': 'partner', 'a partner an in-game trade needs': 'partner',
                 'more chances to find high DV partners': 'quality',
                 'another partner for the collection': 'repeat', 'a missing Pokédex entry': 'completion'}
# A rung is judged on its seeds together, since one seed alone moves the wasted share by several points.
GATE_SEEDS = (7, 8, 9)
GATE_FRAMES = 108000  # 30 game minutes.
# The early postgame Red rung's coin visits need longer than GATE_FRAMES to reach the rematch floor and stop.
GATE_RUNG_FRAMES = {'red/post_game': 895680}
# How far the wasted share may rise at the baseline's milestones, and with more milestones than it, since a
# run that gets further meets more of the game.
GATE_WASTE_POINTS = 2.0
GATE_FURTHER_POINTS = 10.0
GATE_TIMEOUT = 1800
# A change that only adds or renames a goal start reseeds the goals and can fail a rung by luck. A rung that
# fails only on wasted share or milestones plays these seeds on the merge base and the head
# (docs/design/gate-paired-seeds.md). More than GATE_PAIRED_RUNGS such rungs fail without the pairs.
GATE_PAIRED_SEEDS = tuple(range(7, 30))
GATE_PAIRED_POINTS = 1.0
# In post_game a trip to the PC is part of the play, so its waste fails only when it is surely over the limit,
# by this many standard errors.
GATE_POSTGAME_ERRORS = 2
GATE_PAIRED_RUNGS = 5
# The shares of frames under restock, heal and PC goals are reported and never judged: they vary too much
# from seed to seed.
RESTOCK_GOALS = frozenset({'restock', 'buy_balls', 'sell_supplies'})
PC_GOALS = frozenset({'party_box', 'party_upgrade', 'collection_box', 'collection_release'})
SUPPORT = ('restock', 'heal', 'pc')
# Gen II milestones that are not story: contest and tower repeat, and the Bicycle is borrowed at any depth.
ERRANDS = frozenset({'contest', 'tower', 'bicycle'})


def describe(goal):
    if goal is None:
        return ''
    label = getattr(goal, 'label', None)
    if label is not None:
        return label
    title, reason = getattr(goal, 'title', ''), getattr(goal, 'reason', '')
    return f'{title}. {reason}' if title and reason else title or reason


def _hunt(description):
    """(kind, target, title without the place), or None for a description it cannot read."""
    if re.fullmatch(r'Search for a shiny .+', description):
        return 'shiny', None, 'Search for a shiny'
    if match := re.fullmatch(r'Search for a stronger (.+?) in .+', description):
        return 'quality', match[1], f'Search for a stronger {match[1]}'
    if match := re.fullmatch(r'Search for (.+?)( holding .+?)? in .+', description):
        return ('item' if match[2] else 'completion'), match[1], f'Search for {match[1]}{match[2] or ""}'
    if match := re.fullmatch(r'Find (.+?)\. Search .+? for (.+)', description):
        kind = GEN1_PURPOSES.get(match[2], 'other')
        return kind, match[1], f'Find {match[1]} for {match[2]}'
    return None


def story_milestones(policy):
    """The story milestones ``policy`` holds, in story order."""
    return [key for key, held in getattr(policy, 'completed', {}).items()
            if held is not False and key not in ERRANDS]


def row(key, description):
    """(report row, title) of a goal. Hunts split by kind and target, training by trainee."""
    if key in HUNTS and (hunt := _hunt(description)):
        kind, target, title = hunt
        return ' '.join(part for part in (key, kind, target) if part), title
    if key in TRAINING and (match := re.match(r'Train (.+?) (?:toward|to) ', description)):
        return f'{key} {match[1]}', f'Train {match[1]}'
    return key, description


def _partners(run):
    # AUDIT_PARTNERS lists the linked adventures' trainer ids, as the coordinator's broker would send them.
    ids = frozenset(int(value) for value in os.environ.get('AUDIT_PARTNERS', '').split(',') if value.strip())
    if ids:
        run.policy.trade_partners = lambda: ids
    return run


def _open(rom, state, data_root, seed, fair_wild_dvs=None, visited=False):
    from pokesim.runtime.headless import HeadlessRun
    if rom.suffix == '.gbc' and fair_wild_dvs:
        raise ValueError('Fair wild DVs is only for Red, Blue and Yellow')
    # A Gen I rung plays with the rung's seed, and a Gen II rung with the random state its save holds.
    run = _partners(HeadlessRun(rom, state, seed=seed, reseed=rom.suffix != '.gbc', fair_wild_dvs=fair_wild_dvs,
                                data_root=Path(data_root) if data_root else None))
    if visited:
        from .profile_simulation import first_visits_made
        first_visits_made(run.policy, run.frame)
    return run, run.read, run.game


def random_bytes(run):
    if run.generation == 2:
        return tuple(run.data.symbols[name][1] for name in ('hRandomAdd', 'hRandomSub'))
    return GEN1_RANDOM


class GoalSeeds:
    """Give every goal start on one save the same random numbers in every code version.

    Every VBlank interrupt after a goal start writes that frame's number into the game's random bytes before
    the game's own update adds the divider to them. One write at the goal start is not enough: the divider
    read lands a few cycles apart when the music or the people on screen differ, and the two games would
    then stay apart for the rest of the goal.
    """

    def __init__(self, save, seed=7):
        # Seed 7 keeps the save name alone, so older run files still compare.
        self.save = save if seed == 7 else f'{save}\nseed {seed}'
        self.starts = Counter()
        self.stream = None
        self.hooked = None

    def seed(self, key, occurrence):
        return hashlib.sha256(f'{self.save}\n{key}\n{occurrence}'.encode()).digest()

    def start(self, run, key):
        """Reseed the policy now and the game from its next VBlank on, for the next start of ``key``."""
        digest = self.seed(key, self.starts[key])
        self.starts[key] += 1
        run.policy.rng.seed(int.from_bytes(digest[:8], 'big'))
        self.stream = digest, run.pb.frame_count
        if self.hooked is not run:
            run.pb.hook_register(0, VBLANK, self._write, run)
            self.hooked = run
        run.pb.memory[DIVIDER] = 0

    def _write(self, run):
        # Keyed by frame, since a frame with the screen off has no interrupt and would shift a plain counter.
        digest, started = self.stream
        frame = (run.pb.frame_count - started).to_bytes(8, 'big', signed=True)
        memory = run.pb.memory
        for address, value in zip(random_bytes(run), hashlib.blake2b(digest + frame, digest_size=2).digest()):
            memory[address] = value


def idle(run, frames):
    if frames <= 0:
        return
    if run.generation == 2:
        run.tick(frames)
    else:
        run.pb.tick(frames, render=False)
        run.frame += frames


def _least(rows, now, gain):
    """The least total ``gain`` over every pairing of ``rows`` before with ``now`` after. The rows are identical
    copies (progress._kept), so which is which is unknown and a gain counts only when every pairing shows it."""
    return min(sum(gain(before, after) for before, after in zip(rows, order)) for order in permutations(now))


def _experience(before, after):
    return max(0, after.experience - before.experience)


def _learned(before, after):
    return len(set(getattr(after, 'moves', ())) - set(getattr(before, 'moves', ())) - {0})


def _healed(before, after):
    return int(after.hp > before.hp or bool(before.status) > bool(after.status)
               or sum(getattr(after, 'pp', ())) > sum(getattr(before, 'pp', ())))


class RedWins:
    """Counts a won battle with Red as progress of the goal that seeks him, at most once a week of game time. A lost one
    and a climb that never reaches him stay wasted."""

    def __init__(self):
        self.last = None

    def found(self, key, previous, current, frame):
        if key != 'red' or previous is None or current is None or previous.in_battle != 2:
            return []
        from pokesim.gen2.readiness import CLASSES
        from pokesim.gen2.red import WEEK
        from pokesim.planning.monitor import ProgressEvent
        # Only a win pays prize money.
        if (previous.trainer_class != CLASSES['red'] or current.money <= previous.money
                or self.last is not None and frame - self.last < WEEK):
            return []
        self.last = frame
        return [ProgressEvent('red', current.money - previous.money)]


class NpcTrades:
    """Counts a finished in-game trade as progress. Only its mark in the game shows one for a species that is held already."""

    def __init__(self, run):
        self.run, self.marks = run, None
        self.found()

    def found(self):
        from pokesim.planning.monitor import ProgressEvent
        try:
            marks = self._read()
        except Exception:  # A read can fail mid transition.
            return []
        before, self.marks = self.marks, marks
        new = before is not None and any(now & ~old for now, old in zip(marks, before))
        return [ProgressEvent('npc_trade')] if new else []

    def _read(self):
        memory = self.run.pb.memory
        if self.run.generation == 2:
            from pokesim.gen2.npc_trades import flags
            return (flags(memory, self.run.adapter.data),)
        from pokesim.step_events import trade_flags
        return trade_flags(memory)


def _goal_events(key, previous, current, cards=None, demand=None, opened=None):
    """The progress events of ``current`` for goal ``key``. Most reads below cover a gain that keeps the held
    count, so no other event shows it. ``cards`` is (before, after) of wPokegearFlags or None, ``demand`` the
    run's peer demand, and ``opened`` the read the goal's span opened on or None."""
    from pokesim.planning.monitor import ProgressEvent
    from pokesim.planning.progress import _held, _kept, events
    from pokesim.policies.storage import FIELD_MOVE_GOALS
    from pokesim.stalls import evolved_for_peer
    found = events(previous, current)
    # The tree under test may lack the room event, so it is read here too.
    if found == [] and previous is not None and current is not None and getattr(current, 'valid', True) \
            and getattr(previous, 'valid', True) and _held(current) < _held(previous):
        found.append(ProgressEvent('room', _held(previous) - _held(current)))
    # Any goal progresses on experience, since a training detour fights under the goal it left. Each party
    # Pokémon is compared with itself (_kept), so a lead swap or a deposit neither hides nor fakes a gain.
    if previous is not None and current is not None and not found and getattr(current, 'valid', True) \
            and getattr(previous, 'valid', True):
        gained = sum(_least(rows, now, _experience) for rows, now in _kept(previous, current))
        if gained:
            found.append(ProgressEvent('experience', gained))
    # An HM stays in the bag when it is taught, so only the moves show it.
    if previous is not None and current is not None and not found and getattr(current, 'valid', True) \
            and getattr(previous, 'valid', True):
        learned = sum(_least(rows, now, _learned) for rows, now in _kept(previous, current))
        if learned:
            found.append(ProgressEvent('move', learned))
    # A heal with nothing to restore stays wasted.
    if key == 'heal' and previous is not None and current is not None and not found \
            and getattr(current, 'valid', True) and getattr(previous, 'valid', True):
        restored = sum(_least(rows, now, _healed) for rows, now in _kept(previous, current))
        if restored:
            found.append(ProgressEvent('healed', restored))
    # A full current box stops every catch, so a change of box is progress.
    box_before, box_after = getattr(previous, 'active_box', None), getattr(current, 'active_box', None)
    if not found and box_before is not None and box_after is not None and box_after != box_before \
            and getattr(current, 'valid', True) and getattr(previous, 'valid', True):
        found.append(ProgressEvent('box', box_after))
    # These goals only sell or store to free a bag entry or to raise cash another goal waits on. The entry and
    # the cash can change on different reads, so either one counts.
    if key in ('restock', 'sell_supplies', 'bag_room') and previous is not None and current is not None and not found \
            and getattr(current, 'valid', True) and getattr(previous, 'valid', True):
        freed = len(previous.items) - len(current.items)
        if freed > 0 or getattr(current, 'money', 0) > getattr(previous, 'money', 0):
            found.append(ProgressEvent('sold', max(freed, 0)))
    # A gift for a full party waits on a deposit, and Gen II offers a peer only boxed Pokémon.
    if key in ('party_collection_space', 'collection_peer_store') and previous is not None and current is not None \
            and not found \
            and getattr(current, 'valid', True) and getattr(previous, 'valid', True) \
            and len(current.party) < len(previous.party):
        found.append(ProgressEvent('deposit', len(previous.party) - len(current.party)))
    # A PC visit swaps a trainee or a field-move partner into the party. A goal cut short between the deposit
    # and the withdrawal leaves two spans, so each half of the swap counts.
    if (key == 'collection_train_pc' or key in FIELD_MOVE_GOALS) and previous is not None and current is not None \
            and not found \
            and getattr(current, 'valid', True) and getattr(previous, 'valid', True) and previous.party and current.party:
        before, after = Counter(map(_identity, previous.party)), Counter(map(_identity, current.party))
        moved = sum((after - before).values()) or sum((before - after).values())
        if moved:
            found.append(ProgressEvent('trainee', moved))
    # A hatch trip with a full party boxes a Pokémon and brings a stored egg into its slot. Neither half alone
    # gains anything, so the egg counts once the party is back to its size when the span opened and a Pokémon
    # of that party is in the box.
    if key == 'collection_hatch_pc' and opened is not None and previous is not None and current is not None \
            and not found and all(getattr(read, 'valid', True) for read in (opened, previous, current)) \
            and len(current.party) == len(opened.party):
        party, stored = set(map(_identity, previous.party)), set(map(_identity, getattr(previous, 'stored', ())))
        now, boxed = set(map(_identity, current.party)), set(map(_identity, getattr(current, 'stored', ())))
        eggs = sum(1 for mon in current.party if getattr(mon, 'egg', False) and _identity(mon) in stored - party)
        left = sum(1 for mon in opened.party if not getattr(mon, 'egg', False) and _identity(mon) in boxed - now)
        if eggs and left:
            found.append(ProgressEvent('egg', min(eggs, left)))
    if demand and previous is not None and current is not None and not found and getattr(current, 'valid', True) \
            and getattr(previous, 'valid', True) and evolved_for_peer(previous, current, demand):
        found.append(ProgressEvent('evolution', 1))
    # The Pokégear and its cards are story steps that only wPokegearFlags holds.
    if cards is not None and None not in cards and previous is not None and current is not None and not found \
            and getattr(current, 'valid', True) and getattr(previous, 'valid', True) and cards[1] & ~cards[0]:
        found.append(ProgressEvent('card', cards[1] & ~cards[0]))
    return found


def _cards(run):
    """The Pokégear card bits a Gen II run holds, or None in Gen I and on a read that fails."""
    if getattr(run, 'generation', 1) != 2:
        return None
    from pokecore.gen2.ram import Memory

    from ..gen2.kanto import pokegear_cards
    try:
        return pokegear_cards(Memory(run.pb.memory, run.adapter.data))
    except Exception:  # A read can fail mid transition.
        return None


def _identity(mon):
    return mon.species, getattr(mon, 'trainer_id', None), tuple(getattr(mon, 'dvs', ()))


def _levels(snapshot):
    return [[mon.species, mon.level] for mon in getattr(snapshot, 'party', ()) if not getattr(mon, 'egg', False)]


def _released(previous, current, frame):
    """Pokémon a Gen II release visit let go between two reads.

    A withdrawal shows the copy in the party one read before it leaves the box, so this compares sets.
    """
    if len(current.stored) >= len(previous.stored):
        return []
    ident = lambda m: (m.species, m.dvs, m.trainer_id)  # noqa: E731
    now = {ident(m) for m in current.stored + current.party if not m.egg}
    before = {ident(m): m.held_item for m in previous.stored + previous.party if not m.egg}
    return [{'species': species, 'trainer_id': trainer, 'item': item, 'frame': frame}
            for (species, _dvs, trainer), item in before.items() if (species, _dvs, trainer) not in now]


def randomize(code, rom):
    """Set a randomized worker's environment and return the canonical share code, or '' for a clean cartridge.
    Call it before any policy module loads."""
    if not code:
        return ''
    from pokesim.cartridges import identify
    from pokesim.randomized import ENV, validate
    cartridge = identify(Path(rom).read_bytes())
    if cartridge is None:
        raise ValueError('Only a verified cartridge can be randomized')
    code = validate(code, cartridge.version)
    os.environ[ENV] = code
    os.environ['ROM_PATH'] = str(Path(rom).resolve())
    return code


class HuntTurns:
    """The hunt spans of the bot's turn under way (planning/rotation.py). A hunt that had its turn is work done, also when
    it met nothing, so its spans are credited as the turn ends. One given up early stays dry."""

    def __init__(self):
        self.spans, self.turn, self.spent = [], None, 0

    def look(self, policy, goal, span):
        """``span`` is run_one's open span. Returns the dry spans of a turn that ended since the last look."""
        rotation = getattr(getattr(policy, 'turns', None), 'rotation', None) or getattr(
            getattr(policy, 'collection', None), 'rotation', None)
        if rotation is None:
            return []
        ended = []
        if rotation.turns != self.turn:
            ended = [each for each in self.spans if not each[2]] if self.spent >= turns.HUNT_TURN / 2 else []
            self.spans = []
        self.turn, self.spent = rotation.turns, rotation.spent
        if rotation.kind in turns.HUNTS and goal is not None and goal.key in HUNTS and all(each is not span for each in self.spans):
            self.spans.append(span)
        return ended

    def credit(self, policy, goal, span, wasted):
        """Look, and take the spans of an ended turn out of ``wasted``."""
        for each in self.look(policy, goal, span):
            each[2] = each[3]['progressed'] = True
            if each[3]['closed'] is not None:
                wasted[each[0]] -= each[1]


def run_one(args, watch=None):
    """Play one checkpoint and write its run file. ``watch(run, snapshot)`` ends the run early when true."""
    randomizer = randomize(args.randomizer, args.rom)
    from pokesim.planning.monitor import Monitor
    from .waste import SpanTrace, bounded, unresolved
    run, read, game = _open(Path(args.rom), Path(args.state), args.data_root, args.seed, args.fair_wild_dvs,
                            getattr(args, 'visited', False))
    idle(run, args.lead_in)
    seeds = GoalSeeds(Path(args.state).name, args.seed) if args.reseed_goals else None
    monitor = Monitor()
    start = run.frame
    titles, spans, wasted = {}, Counter(), Counter()
    stand_downs = []
    errors = 0
    recoveries = getattr(run.policy, 'recoveries', 0)
    snapshot = read()
    invariants = run.invariants
    cards = _cards(run)
    party = [_levels(snapshot)]
    span = None  # [row, frames, progressed, its record in the span trace, the snapshot it opened on]
    trace = SpanTrace(run.generation, game, start)
    # A Gen I errand keeps its label only outside battle, so its span waits here through a wild battle on
    # the way and goes on after it.
    paused = None

    def close(done, how):
        spans[done[0]] += 1
        if not done[2]:
            wasted[done[0]] += done[1]
        trace.close(done[3], how)
    hunts, wins, trades = HuntTurns(), RedWins(), NpcTrades(run)
    seeded = None  # The goal key the last reseed was for. Seeds follow goal keys, not rows.
    # The story milestones held when the policy first read them. Gen I starts on a boot goal and reads them
    # on its first decision after it.
    held = None
    first = {}  # The frame into the run each milestone earned after ``held`` was first held.
    released = []
    # Run attempts the battle stance made and the ones that failed, per row.
    flees = defaultdict(Counter)
    counted = Counter(getattr(run.policy, 'flees', None) or {})
    while run.frame - start < args.frames:
        before = run.frame
        try:
            run.step(snapshot)
            standing = invariants.stood
        except Exception as error:  # Count it and go on, as the managed loop does.
            standing = []
            errors += 1
            if errors > 50:
                print('too many errors', repr(error), file=sys.stderr)
                break
            idle(run, 60)
        try:
            current = read()
        except Exception:  # A snapshot read can fail mid transition.
            current = None
        cards_now = _cards(run)
        goal = run.policy.goal
        if held is None and goal is not None and (run.generation == 2 or getattr(run.policy, 'completed', None)):
            held = story_milestones(run.policy)
        if held is not None:
            for milestone in story_milestones(run.policy):
                if milestone not in held:
                    first.setdefault(milestone, run.frame - start)
        # A label held between decisions changes no play, so its steps go under the goal it stands over.
        goal = getattr(run.policy, 'held_pick', None) or goal
        key = goal.key if goal is not None else 'none'
        line, title = row(key, describe(goal))
        titles.setdefault(line, title)
        if span is None or span[0] != line:
            fighting = bool(getattr(snapshot, 'in_battle', 0))
            if paused is not None and paused[0] == line:
                close(span, 'resume')
                span, paused = paused, None
            else:
                if span is not None and fighting and paused is None:
                    paused = span
                elif span is not None:
                    close(span, 'battle' if fighting else 'switch')
                if paused is not None and not fighting:
                    close(paused, 'dropped')
                    paused = None
                span = [line, 0, False, trace.open(line, key, before, snapshot, cards), snapshot]
            monitor.start(line)
        found = _goal_events(key, snapshot, current, (cards, cards_now), getattr(run.policy, 'demand', None), span[4])
        found += wins.found(key, snapshot, current, run.frame) + trades.found()
        if seeds is not None and seeded != key:
            seeds.start(run, key)
        seeded = key
        spent = run.frame - before
        monitor.observe(line, spent, found)
        span[1] += spent
        trace.step(span[3], run.frame, spent, found, current, cards_now)
        # A span also counts when its own story objective, not done when it opened, shows done inside it.
        span[2] = span[2] or bool(found) or span[3]['done'] is not None
        hunts.credit(run.policy, goal, span, wasted)
        now = Counter(getattr(run.policy, 'flees', None) or {})
        if now != counted:
            flees[line].update(now - counted)
            counted = now
        for stood in standing:
            stand_downs.append({'key': stood, 'goal': line, 'frame': run.frame})
        if current is not None and run.generation == 2 and key == 'collection_release':
            released += _released(snapshot, current, run.frame)
        if current is not None:
            snapshot = current
        if cards_now is not None:
            cards = cards_now
        if watch is not None and watch(run, snapshot):
            break
    run.stop()
    party.append(_levels(snapshot))
    story = story_milestones(run.policy)
    frames = dict(monitor.frames)
    for left, how in ((span, 'open'), (paused, 'paused')):
        if left is not None:
            trace.close(left[3], how)
    dry, credited, shown = bounded(trace.spans)
    result = {
        'state': str(args.state), 'game': game, 'frames': sum(frames.values()), 'errors': errors,
        'shares': monitor.shares(), 'frames_by_goal': frames, 'titles': titles,
        'spans': dict(spans), 'wasted': dict(wasted), 'open_span': span and span[:3],
        'paused_span': paused and paused[:3], 'span_list': trace.spans, 'story_frames': first,
        'bounded': {'wasted': dry, 'credited': credited, 'shown': shown}, 'unresolved': unresolved(trace.spans),
        'stand_downs': stand_downs, 'reloads': 0, 'party_levels': party,
        'recoveries': getattr(run.policy, 'recoveries', 0) - recoveries,
        'released': released, 'reseed_goals': bool(seeds), 'lead_in': args.lead_in, 'rows': True,
        'flees': {line: dict(counts) for line, counts in flees.items()}, 'randomizer': randomizer,
        'fair_wild_dvs': bool(args.fair_wild_dvs),
        'story': [key for key in story if key not in (story if held is None else held)],
        'invariants': invariants.report(),
    }
    Path(args.out).write_text(json.dumps(result, indent=1), encoding='utf-8')
    return result


def prepare(rom, code):
    """Set the environment the policy modules read at import and return (cartridge, share code)."""
    from pokesim.cartridges import identify
    cartridge = identify(Path(rom).read_bytes())
    if cartridge is None:
        raise SystemExit(f'{rom} is not a verified cartridge')
    if cartridge.generation == 1:
        from pokesim.game_data import VARIANT_ENV
        wanted = 'yellow' if cartridge.version == 'yellow' else 'red'
        if os.environ.get(VARIANT_ENV, wanted) != wanted or 'pokesim.policies' in sys.modules:
            raise SystemExit(f'{cartridge.version} needs {VARIANT_ENV}={wanted}')
        os.environ[VARIANT_ENV] = wanted
    if code:
        from pokesim.randomized import ENV, validate
        code = validate(code, cartridge.version)
        os.environ[ENV] = code
        os.environ['ROM_PATH'] = str(Path(rom).resolve())
    return cartridge, code or ''


def _bundle(run, snap, folder, before, reason, missing, game_minute, marks, kind='ladder'):
    from pokesim.runtime.capture import keep_run
    goal = getattr(run.policy, 'goal', None)
    details = run.policy.details()
    report = {'kind': kind, 'reason': reason, 'game_minute': game_minute, 'next_rungs': missing[:2],
              'map': getattr(snap, 'map_name', None) or hex(snap.map), 'goal': getattr(goal, 'key', None),
              'objective': (details.get('objective') or {}).get('title'), 'policy_reason': details.get('reason'),
              'marks': [title for _, _, title in marks][-5:]}
    bundle = keep_run(run, folder / 'stalls' / f'stall-{game_minute:05d}m', report,
                      before=None if before is None else before[1], compress=True)
    return {'bundle': bundle.relative_to(folder).as_posix(), **report, 'has_before': before is not None}


def _cartridges(folder):
    return {hashlib.sha1(path.read_bytes()).hexdigest(): path for path in sorted(folder.iterdir())
            if path.is_file() and path.stat().st_size <= 0x800000}


class GateWatch:
    """Ends a gate run at its first stall: nothing achieved for ``quiet`` game minutes, one battle running
    ``battle`` game minutes, or a retry loop. The stall's bundle starts from the rung, so it replays the
    whole run."""

    def __init__(self, folder, rung_state, quiet, battle):
        from pokesim.scenarios import Gen1Watch, Gen2Watch
        from pokesim.stalls import FRAMES_PER_GAME_MINUTE
        self.kinds, self.minute = (Gen1Watch, Gen2Watch), FRAMES_PER_GAME_MINUTE
        self.folder, self.before, self.quiet, self.battle = folder, (0, rung_state), quiet, battle
        self.watch = self.since = self.stall = None

    def __call__(self, run, snap):
        if self.watch is None:
            self.watch = self.kinds[run.generation - 1](run)
        self.watch.observe(snap)
        clock = self.watch.clock
        if run.generation == 2 and snap.started and run.waiting(snap):
            clock.progress(run.frame, 0)
        marks = self.watch.marks(snap)
        self.since = self.watch.battle_clock(snap, self.since, run.frame)
        quiet = clock.counted(run.frame) >= self.quiet * self.minute
        hung = self.since is not None and run.frame - self.since >= self.battle * self.minute
        if not (quiet or hung or self.watch.loop):
            return False
        reason = (f'a retry loop: {self.watch.loop}' if self.watch.loop else
                  f'nothing achieved for {self.quiet} game minutes' if quiet else
                  f'a battle ran for {self.battle} game minutes')
        self.stall = _bundle(run, snap, self.folder, self.before, reason, [], run.frame // self.minute, marks,
                             kind='gate')
        return True


def gate_rung(args):
    """Play one rung for the gate. Each rung needs its own process, since the cartridge and the share code
    pick the policy modules' tables at import."""
    info = json.loads((args.ladder / 'ladder.json').read_text(encoding='utf-8'))
    rom = _cartridges(args.roms).get(info['rom_sha1'])
    if rom is None:
        raise SystemExit(f'no cartridge in {args.roms} has SHA-1 {info["rom_sha1"]}')
    _, code = prepare(rom, info['randomizer'])
    from pokesim.scenarios import gen2_data_root
    args.out.mkdir(parents=True, exist_ok=True)
    state = args.ladder / args.rung / 'start.state'
    data_root = args.data_root or (gen2_data_root() if info['generation'] == 2 else None)
    watch = GateWatch(args.out, state, args.quiet, args.battle_minutes)
    # The diploma and Professor Oak come once in a game's life, and a rung after the Champion would always start with them.
    audit = argparse.Namespace(rom=rom, state=state, frames=args.frames, out=args.out / 'run.json', data_root=data_root,
                               seed=args.seed, reseed_goals=True, lead_in=0, randomizer=code, fair_wild_dvs=None,
                               visited=args.rung == 'post_game')
    result = run_one(audit, watch)
    summary = {'ladder': args.ladder.name, 'rung': args.rung, 'seed': args.seed, 'randomizer': code,
               'frames': result['frames'], 'errors': result['errors'], 'stall': watch.stall, **shares(result),
               'story': result['story'], 'invariants': result['invariants']}
    (args.out / 'summary.json').write_text(json.dumps(summary, indent=1) + '\n', encoding='utf-8')
    return 0


def mean_result(runs):
    """One rung's gate result from its runs on several seeds. A failed run fails the rung."""
    first = runs[0]
    failed = [run for run in runs if run.get('failed')]
    if failed:
        return {'ladder': first['ladder'], 'rung': first['rung'], 'seeds': [run['seed'] for run in runs],
                'failed': ', '.join(f'seed {run["seed"]}: {run["failed"]}' for run in failed)}
    stalled = [run['stall'] for run in runs if run['stall']]
    story = []
    for run in runs:
        story += [key for key in run.get('story', []) if key not in story]
    result = {'ladder': first['ladder'], 'rung': first['rung'], 'randomizer': first.get('randomizer', ''),
              'seeds': [run['seed'] for run in runs], 'frames': sum(run['frames'] for run in runs),
              'errors': _mean(run['errors'] for run in runs), 'stall': stalled[0] if stalled else None,
              'stalls': len(stalled), 'waste': _mean(run['waste'] for run in runs),
              **{kind: _mean(run[kind] for run in runs) for kind in SUPPORT},
              'milestones': _mean(len(run.get('story', [])) for run in runs), 'story': story,
              'runs': [{key: run.get(key) for key in ('seed', 'frames', 'errors', 'stall', 'waste', *SUPPORT, 'story',
                                                      'bounded', 'unresolved')}
                       for run in runs]}
    counted = [run for run in runs if 'invariants' in run]   # An older tree has none.
    if counted:
        # Each counter's worst value over the seeds, as [value, key, seed].
        result['invariants'] = {metric: max(([*run['invariants'][metric], run['seed']] for run in counted
                                             if metric in run['invariants']), key=lambda worst: worst[0])
                                for metric in counted[0]['invariants'] if metric != 'tripped'}
        result['invariants']['tripped'] = [[run['seed'], kind, message] for run in counted
                                           for kind, message in run['invariants']['tripped'].items()]
    return result


def _mean(values):
    values = list(values)
    return round(sum(values) / len(values), 2)


def stalls(result):
    return result.get('stalls', 1 if result.get('stall') else 0)


def milestones(result):
    if 'milestones' in result:
        return result['milestones']
    return None if result.get('story') is None else len(result['story'])


def reach(result, base):
    """1 when ``result`` earned more story milestones than the baseline, -1 fewer, 0 as many or unknown. The
    count ranks them, not the names, since Kanto badges come in any order."""
    earned, before = milestones(result), milestones(base)
    if earned is None or before is None:
        return 0
    return (earned > before) - (earned < before)


def compare(results, baseline, points=GATE_WASTE_POINTS, further=GATE_FURTHER_POINTS):
    """What a gate run did worse than the baseline, one line each. A failed run or a tripped invariant counter
    fails a rung whatever its baseline. A rung with more milestones may waste ``further`` points more."""
    problems = []
    for result in results:
        name = f'{result["ladder"]}/{result["rung"]}'
        base = baseline.get(name)
        seeds = len(result.get('seeds', ()))
        problems += [f'{name}: {kind} on seed {seed}, {message}'
                     for seed, kind, message in (result.get('invariants') or {}).get('tripped', [])]
        if result.get('failed'):
            problems.append(f'{name}: the run failed, {result["failed"]}')
        elif base is not None:
            if stalls(result) > stalls(base):
                count = f', {stalls(result)} of {seeds} seeds, {stalls(base)} before' if seeds else ''
                problems.append(f'{name}: a new stall, {result["stall"]["reason"]}{count}')
            if result['errors'] > base['errors']:
                problems.append(f'{name}: {result["errors"]:g} errors, {base["errors"]:g} before')
            ahead = reach(result, base)
            if ahead < 0 and seeds:
                problems.append(f'{name}: {milestones(result):g} story milestones a seed, {milestones(base):g} before')
            elif ahead < 0:
                missed = next((key for key in base['story'] if key not in result['story']), base['story'][-1])
                problems.append(f'{name}: stopped before {missed}, which the baseline reached')
            elif result['waste'] - base['waste'] > (further if ahead else points):
                past = f', more than {further:g} points up past the baseline to {result["story"][-1]}' if ahead else ''
                problems.append(f'{name}: {result["waste"]:.1f}% wasted, {base["waste"]:.1f}% before{past}')
    return problems


def level(result, base):
    """``result`` with ``base``'s story milestones, so ``compare`` judges everything else."""
    return dict(result, milestones=milestones(base), story=base.get('story'))


def pairable(results, baseline, points=GATE_WASTE_POINTS):
    """The results whose only problems are wasted share, fewer story milestones or both, which the paired
    stage judges again."""
    found = []
    for result in results:
        base = baseline.get(f'{result["ladder"]}/{result["rung"]}')
        if base is None or not compare([result], baseline, points):
            continue
        behind = reach(result, base) < 0
        if not compare([level(result, base) if behind else result], baseline, float('inf')):
            found.append(result)
    return found


def shares(result):
    """A run's wasted, restock, heal and PC shares, in percent of its frames."""
    under = Counter()
    for line, frames in result['frames_by_goal'].items():
        key = line.split(' ', 1)[0]
        if key in RESTOCK_GOALS:
            under['restock'] += frames
        elif key == 'heal':
            under['heal'] += frames
        elif key in PC_GOALS or (key.startswith('collection_') and key.endswith('_pc')):
            under['pc'] += frames
    whole = max(result['frames'], 1)
    found = {'waste': round(100 * sum(result['wasted'].values()) / whole, 2),
             **{kind: round(100 * under[kind] / whole, 2) for kind in SUPPORT}}
    # Reported and never judged. An older run file has neither.
    if 'bounded' in result:
        found['bounded'] = round(100 * result['bounded']['wasted'] / whole, 2)
        found['unresolved'] = round(100 * result['unresolved'] / whole, 2)
    return found


def paired(pairs, points=GATE_PAIRED_POINTS, errors=0):
    """The judgment on one rung's (seed, base waste, head waste) pairs. It passes when the mean difference less
    ``errors`` standard errors, rounded as they print, is at most ``points``."""
    differences = [head - base for _, base, head in pairs]
    mean = round(statistics.fmean(differences), 2)
    error = round(statistics.stdev(differences) / len(differences) ** 0.5, 2) if len(differences) > 1 else 0.0
    return {'pairs': [list(pair) for pair in pairs], 'mean': mean, 'error': error,
            'median': round(statistics.median(differences), 2), 'passed': mean - errors * error <= points}


def paired_milestones(pairs):
    """The judgment on one rung's (seed, base count, head count) story milestone pairs. It passes when the mean
    difference is not below zero by more than its standard error."""
    verdict = paired(pairs)
    differences = [head - base for _, base, head in pairs]
    return dict(verdict, gained=sum(difference > 0 for difference in differences),
                lost=sum(difference < 0 for difference in differences), passed=verdict['mean'] >= -verdict['error'])


def past_baseline(results, baseline, further=GATE_FURTHER_POINTS):
    """A line for each rung that passed with more story milestones than the baseline."""
    found = []
    for result in results:
        name = f'{result["ladder"]}/{result["rung"]}'
        base = baseline.get(name)
        if (base is None or result.get('failed') or reach(result, base) <= 0
                or compare([result], baseline, further=further)):
            continue
        new = ', '.join(key for key in result['story'] if key not in base['story'])
        if 'seeds' in result:
            gain = (f'{milestones(result):g} story milestones a seed past the baseline\'s {milestones(base):g}'
                    + (f', newly earned {new}' if new else ''))
        else:
            gain = f'earned {new} past the baseline'
        found.append(f'{name}: {gain}, at {result["waste"]:.1f}% wasted, '
                     f'{base["waste"]:.1f}% before. Rewrite its baseline in a reviewed change.')
    return found
