"""Play one ladder rung or checkpoint headless and audit where its frames go.

``run_one`` is the runner behind ``python -m pokesim.replay audit run``, and ``gate_rung`` the one behind
``tools/stage_ladder.py gate-rung``, which the ladder gate and ``python -m pokesim.replay`` start in a
process of their own. The policy modules load inside ``run_one``, after ``randomize`` or ``prepare`` has
set the worker's environment, since Gen I modules read their tables at import time. Only the standard
library and pokecore's Gen I names load with this module.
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
from pokesim.stalls import GATE_QUIET as GATE_QUIET

# hRandomAdd and hRandomSub in pret/pokered, which Yellow keeps. Gold, Silver and Crystal read theirs from the symbols.
GEN1_RANDOM = (H_RANDOM_ADD, H_RANDOM_SUB)
DIVIDER = 0xFF04  # Any write restarts the divider at zero.
VBLANK = 0x0040  # The VBlank interrupt vector, the same in all six games.
HUNTS = frozenset({'collection_hunt', 'collection_fish', 'collection_field', 'collect_hunt'})
TRAINING = frozenset({'collection_train', 'collect_train'})
# The reason a Red, Blue or Yellow hunt gives for its trip, and the hunt kind it stands for.
GEN1_PURPOSES = {'a partner another adventure needs': 'partner', 'more chances to find high DV partners': 'quality',
                 'another partner for the collection': 'repeat', 'a missing Pokédex entry': 'completion'}
# The gate plays 30 game minutes from every rung on each of three goal seeds and judges the rung on the
# three runs together: how many stalled, and the mean errors, story milestones and wasted share. One seed
# alone moved the wasted share by several points on a change that did not touch that rung. It fails on
# more stalls, more errors, or fewer story milestones than the baseline earned. At the baseline's count
# of milestones, a wasted share up by more than two points fails. A rung that earns more passes up to ten
# points, since a run that gets further also meets more of the game, and the gate names it for a
# reviewed baseline rewrite. Its stall watch is shorter than the snapshot's to fit the batch.
GATE_SEEDS = (7, 8, 9)
GATE_FRAMES = 108000
# A rung that plays its own frames in place of GATE_FRAMES. The early postgame Red rung's coin visits need
# longer than 30 game minutes to reach the rematch floor and stop, so a visit that stands down on every stop
# shows there as a retry loop.
GATE_RUNG_FRAMES = {'red/post_game': 895680}
GATE_WASTE_POINTS = 2.0
GATE_FURTHER_POINTS = 10.0
GATE_TIMEOUT = 1800
# Three seeds move a rung's wasted share by about three points when a change only adds or renames a goal
# start, since the goals reseed from there, and can turn a won fight into a lost one. So a rung that fails
# on its wasted share, its story milestones or both, and on nothing else, plays seeds 7 to 29 on the merge
# base and the head. It passes when the head wastes at most a point more on the mean of the 23 pairs and
# its mean milestone difference is not below zero by more than its standard error
# (docs/design/gate-paired-seeds.md). More than five such rungs fail without the pairs.
GATE_PAIRED_SEEDS = tuple(range(7, 30))
GATE_PAIRED_POINTS = 1.0
GATE_PAIRED_RUNGS = 5
# A restock that walks a long way and buys one ball counts as progress, so the wasted share never sees its
# time. The gate keeps the share of frames under restock, heal and PC goals for each rung and judges none:
# their spread from seed to seed on main is above the paired limit (docs/design/gate-paired-seeds.md).
RESTOCK_GOALS = frozenset({'restock', 'buy_balls', 'sell_supplies'})
PC_GOALS = frozenset({'party_box', 'party_upgrade', 'collection_box', 'collection_release'})
SUPPORT = ('restock', 'heal', 'pc')
# The share of decide pipeline decisions a rung agrees on before a switch, from the decide pipeline design.
PIPELINE_BAR = 0.95
# Gold, Silver and Crystal also note their last Bug-Catching Contest and Battle Tower visit and the Bicycle
# loan among the milestones. None of them is story: the first two repeat, and the story borrows the Bicycle
# at any depth, so a rung that fetched it earned no more story than one that had it.
ERRANDS = frozenset({'contest', 'tower', 'bicycle'})


def describe(goal):
    """A goal's description: the Gold, Silver or Crystal label, or the Red, Blue or Yellow title and reason."""
    if goal is None:
        return ''
    label = getattr(goal, 'label', None)
    if label is not None:
        return label
    title, reason = getattr(goal, 'title', ''), getattr(goal, 'reason', '')
    return f'{title}. {reason}' if title and reason else title or reason


def _hunt(description):
    """The hunt kind, its target and a title without the place, or None for a description it cannot read."""
    if re.fullmatch(r'Search for a shiny in .+', description):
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
    """The story milestones ``policy`` holds, in story order. Red, Blue and Yellow check each one every
    decision, from the starter through the eight badges to the Champion. Gold, Silver and Crystal note
    each one the save holds with its frame before their story picks a goal, from the starter to Red."""
    return [key for key, held in getattr(policy, 'completed', {}).items()
            if held is not False and key not in ERRANDS]


def row(key, description):
    """The report row of a goal and its title. Hunts split by kind and target, training by trainee."""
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


def _open(rom, state, data_root, seed, fair_wild_dvs=None):
    from pokesim.runtime.headless import HeadlessRun
    if rom.suffix == '.gbc' and fair_wild_dvs:
        raise ValueError('Fair wild DVs is only for Red, Blue and Yellow')
    # A Gen I rung plays with the rung's seed, and a Gen II rung with the random state its save holds.
    run = _partners(HeadlessRun(rom, state, seed=seed, reseed=rom.suffix != '.gbc', fair_wild_dvs=fair_wild_dvs,
                                data_root=Path(data_root) if data_root else None))
    return run, run.read, run.game


def random_bytes(run):
    """The addresses of hRandomAdd and hRandomSub for the run's cartridge."""
    if run.generation == 2:
        return tuple(run.data.symbols[name][1] for name in ('hRandomAdd', 'hRandomSub'))
    return GEN1_RANDOM


class GoalSeeds:
    """Give every goal start on one save the same random numbers in every code version.

    A goal start picks a stream of seeds, and every VBlank interrupt after it writes the one for that
    frame into the game's random bytes before the game's own update adds the divider to them. A single write at
    the goal start is not enough. The divider read inside each update lands a few cycles apart when
    the music or the people on screen differ, so the two games would drift one apart now and then and
    stay apart for the rest of the goal. Writing each frame keeps any such difference inside one frame.
    """

    def __init__(self, save, seed=7):
        # Seed 7, the default, keeps the save name alone, so runs made before the seed joined the key
        # still compare with new ones.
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
        # The number follows the frames since the goal start, so a frame with the screen off and no
        # interrupt does not shift every number after it.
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
    """The least total ``gain`` over the ways to pair a group's rows before (``rows``) with its rows after
    (``now``). A group's members are identical copies (progress._kept), so which copy is which is unknown, and a
    gain counts only when every pairing shows it. A group is a few party rows at most."""
    return min(sum(gain(before, after) for before, after in zip(rows, order)) for order in permutations(now))


def _experience(before, after):
    return max(0, after.experience - before.experience)


def _learned(before, after):
    return len(set(getattr(after, 'moves', ())) - set(getattr(before, 'moves', ())) - {0})


def _healed(before, after):
    return int(after.hp > before.hp or bool(before.status) > bool(after.status)
               or sum(getattr(after, 'pp', ())) > sum(getattr(before, 'pp', ())))


def _goal_events(key, previous, current, cards=None, demand=None, opened=None):
    """The progress events of ``current`` for goal ``key``. Any goal also progresses on experience. A level
    can take many battles, and a training detour fights its battles while the policy reports the goal it
    detoured from, so a span that gained experience was not wasted. ``cards`` is the run's Pokégear cards
    before and after, or None where the run has no Pokégear. ``opened`` is the read the goal's span opened
    on, or None where the caller keeps none."""
    from pokesim.planning.monitor import ProgressEvent
    from pokesim.planning.progress import _held, _kept, events
    from pokesim.policies.storage import FIELD_MOVE_GOALS
    from pokesim.stalls import evolved_for_peer
    found = events(previous, current)
    # A Pokémon let go frees a slot. The tree under test may predate that event, so the audit reads it
    # here too and every tree it compares is measured the same way.
    if found == [] and previous is not None and current is not None and getattr(current, 'valid', True) \
            and getattr(previous, 'valid', True) and _held(current) < _held(previous):
        found.append(ProgressEvent('room', _held(previous) - _held(current)))
    # The experience, move and heal reads below compare each party Pokémon with itself (_kept), as the level
    # event does, so a lead swap or a deposit that closes the party's gap neither hides a gain nor reads one
    # Pokémon's gain off another of its species. Identical copies pair up (_least), so one copy's gain is
    # never hidden by another copy's moves or loss.
    if previous is not None and current is not None and not found and getattr(current, 'valid', True) \
            and getattr(previous, 'valid', True):
        gained = sum(_least(rows, now, _experience) for rows, now in _kept(previous, current))
        if gained:
            found.append(ProgressEvent('experience', gained))
    # A taught move changes only the party member's moves. An HM stays in the bag, so no other event
    # shows it, yet the move is the whole of the goal. A Yellow run taught Surf at the Fuchsia Pokémon
    # Center, and all 2502 frames of it read as wasted.
    if previous is not None and current is not None and not found and getattr(current, 'valid', True) \
            and getattr(previous, 'valid', True):
        learned = sum(_least(rows, now, _learned) for rows, now in _kept(previous, current))
        if learned:
            found.append(ProgressEvent('move', learned))
    # A heal that restores HP, status or PP was needed, so its trip is support for the goal behind it.
    # A heal that loops or repeats with nothing to restore gains nothing and stays wasted.
    if key == 'heal' and previous is not None and current is not None and not found \
            and getattr(current, 'valid', True) and getattr(previous, 'valid', True):
        restored = sum(_least(rows, now, _healed) for rows, now in _kept(previous, current))
        if restored:
            found.append(ProgressEvent('healed', restored))
    # A PC visit that makes another box the current one keeps the held count, so no other event shows it,
    # yet a full current box stops every catch until that visit.
    box_before, box_after = getattr(previous, 'active_box', None), getattr(current, 'active_box', None)
    if not found and box_before is not None and box_after is not None and box_after != box_before \
            and getattr(current, 'valid', True) and getattr(previous, 'valid', True):
        found.append(ProgressEvent('box', box_after))
    # A restock sells only to free an entry in a crowded bag or to raise cash it lacks. A full bag picks up
    # no item ball and a short purse buys nothing, so a sale is support for the goal behind it, though it
    # gains no item. A Yellow restock after the Silph Scope sold one item at the Lavender Mart on the way
    # to the tower. The entry and the cash can change on different reads, so either one counts. In Gold,
    # Silver and Crystal a run with no ball and less cash than one costs sells its least valuable item under
    # its own goal, and the ball it buys next waits on that sale. A Red, Blue or Yellow PC visit that stores
    # spent key items (bag_room) frees entries the same way, for the Bicycle or HM02 it waits on.
    if key in ('restock', 'sell_supplies', 'bag_room') and previous is not None and current is not None and not found \
            and getattr(current, 'valid', True) and getattr(previous, 'valid', True):
        freed = len(previous.items) - len(current.items)
        if freed > 0 or getattr(current, 'money', 0) > getattr(previous, 'money', 0):
            found.append(ProgressEvent('sold', max(freed, 0)))
    # A gift for a full party waits on a deposit, which keeps the held count, so no other event shows it,
    # yet it is the whole of the goal. In Red's postgame a better Dugtrio copy filled the party, and the
    # Eevee gift then waited on a deposit at the Vermilion Pokémon Center. Gold, Silver and Crystal offer
    # a peer only boxed Pokémon, so storing a party copy for one is the whole of its goal the same way.
    if key in ('party_collection_space', 'collection_peer_store') and previous is not None and current is not None \
            and not found \
            and getattr(current, 'valid', True) and getattr(previous, 'valid', True) \
            and len(current.party) < len(previous.party):
        found.append(ProgressEvent('deposit', len(previous.party) - len(current.party)))
    # A PC visit that swaps the trainee into the party keeps the held count, so no other event shows it,
    # yet it is the whole of the preparation goal. A goal cut short between the deposit and the withdrawal
    # leaves two spans, so each half of the swap counts. A Red, Blue or Yellow visit that brings a stored
    # field-move partner into the party is the same swap, and the teach waits on it. A Yellow run past the
    # League withdrew a stored flier to teach it Fly, and all 5,112 frames of that visit read as wasted.
    if (key == 'collection_train_pc' or key in FIELD_MOVE_GOALS) and previous is not None and current is not None \
            and not found \
            and getattr(current, 'valid', True) and getattr(previous, 'valid', True) and previous.party and current.party:
        before, after = Counter(map(_identity, previous.party)), Counter(map(_identity, current.party))
        moved = sum((after - before).values()) or sum((before - after).values())
        if moved:
            found.append(ProgressEvent('trainee', moved))
    # A hatch trip with a full party sends a Pokémon to the box, after a hatch the one that hatched, and
    # brings a stored egg into the slot it freed. The trip keeps the held count, so no other event shows it,
    # yet the egg is the whole of its goal. Neither half alone gains anything: the egg counts on the read
    # that brings it, once the party is back to its size on the read the span opened on and a Pokémon of
    # that party is in the box. A Gold run past the League hatched an egg with a full party, and all 8,298
    # frames of the trip that swapped it for the next egg read as wasted.
    if key == 'collection_hatch_pc' and opened is not None and previous is not None and current is not None \
            and not found and all(getattr(read, 'valid', True) for read in (opened, previous, current)) \
            and len(current.party) == len(opened.party):
        party, stored = set(map(_identity, previous.party)), set(map(_identity, getattr(previous, 'stored', ())))
        now, boxed = set(map(_identity, current.party)), set(map(_identity, getattr(current, 'stored', ())))
        eggs = sum(1 for mon in current.party if getattr(mon, 'egg', False) and _identity(mon) in stored - party)
        left = sum(1 for mon in opened.party if not getattr(mon, 'egg', False) and _identity(mon) in boxed - now)
        if eggs and left:
            found.append(ProgressEvent('egg', min(eggs, left)))
    # An evolution keeps the held count, so no other event shows one that makes a copy a linked adventure
    # wants (stalls.evolved_for_peer), yet it is the whole of a stone's goal. ``demand`` is the run's peer
    # demand. A Crystal run past the League whose stones went only to spare copies made nine of them, and
    # 19,920 frames of its stone goals on one seed read as wasted.
    if demand and previous is not None and current is not None and not found and getattr(current, 'valid', True) \
            and getattr(previous, 'valid', True) and evolved_for_peer(previous, current, demand):
        found.append(ProgressEvent('evolution', 1))
    # The Pokégear and each of its cards are story steps of their own, yet only wPokegearFlags holds them,
    # so no other event shows them. ``cards`` holds that byte before and after. The story fetches the Radio
    # Card before it boards the S.S. Aqua, and all 5,544 frames of a Gold run's Radio Card span read as wasted.
    if cards is not None and None not in cards and previous is not None and current is not None and not found \
            and getattr(current, 'valid', True) and getattr(previous, 'valid', True) and cards[1] & ~cards[0]:
        found.append(ProgressEvent('card', cards[1] & ~cards[0]))
    return found


def _cards(run):
    """The Pokégear cards a Gold, Silver or Crystal run holds (gen2.kanto.pokegear_cards). Red, Blue and
    Yellow have no Pokégear, and a read that fails gives None."""
    if getattr(run, 'generation', 1) != 2:
        return None
    from pokecore.gen2.ram import Memory

    from ..gen2.kanto import pokegear_cards
    try:
        return pokegear_cards(Memory(run.pb.memory, run.adapter.data))
    except Exception:  # A read can fail mid transition, as a snapshot read can. The next one counts.
        return None


def _identity(mon):
    return mon.species, getattr(mon, 'trainer_id', None), tuple(getattr(mon, 'dvs', ()))


def _levels(snapshot):
    """Species and level of each party member, so a report can tell training that gains from training that idles."""
    return [[mon.species, mon.level] for mon in getattr(snapshot, 'party', ()) if not getattr(mon, 'egg', False)]


def _released(previous, current, frame):
    """Pokémon a Gen II release visit let go between two reads.

    A withdrawal shows the copy in the party one read before it leaves the box, so this compares sets of
    Pokémon by species, trainer and DVs, and reads the held item from the copy that left.
    """
    if len(current.stored) >= len(previous.stored):
        return []
    ident = lambda m: (m.species, m.dvs, m.trainer_id)  # noqa: E731
    now = {ident(m) for m in current.stored + current.party if not m.egg}
    before = {ident(m): m.held_item for m in previous.stored + previous.party if not m.egg}
    return [{'species': species, 'trainer_id': trainer, 'item': item, 'frame': frame}
            for (species, _dvs, trainer), item in before.items() if (species, _dvs, trainer) not in now]


def randomize(code, rom):
    """Set the environment a randomized adventure's worker runs in and return the canonical share code,
    or '' for a clean cartridge. Call it before any policy module loads."""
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


def run_one(args, watch=None):
    """Play one checkpoint and write its run file. ``watch``, called with the run and each snapshot, ends
    the run early when it returns true, as the ladder gate does on a stall."""
    randomizer = randomize(args.randomizer, args.rom)
    from pokesim.planning.monitor import Monitor
    from .waste import SpanTrace, bounded, unresolved
    run, read, game = _open(Path(args.rom), Path(args.state), args.data_root, args.seed, args.fair_wild_dvs)
    idle(run, args.lead_in)
    seeds = GoalSeeds(Path(args.state).name, args.seed) if args.reseed_goals else None
    monitor = Monitor()
    start = run.frame
    titles, spans, wasted = {}, Counter(), Counter()
    stand_downs = []
    errors = 0
    recoveries = getattr(run.policy, 'recoveries', 0)
    snapshot = read()
    # The invariant counters, which also name the stand-downs. The run counts each decision as the
    # application's worker does (HeadlessRun.step), and the first counts nothing.
    invariants = run.invariants
    cards = _cards(run)
    party = [_levels(snapshot)]
    span = None  # [row, frames, progressed, its record in the span trace]
    # Every span in order with its frames, events and story objective, for the design note's bounded join.
    # It is reported and never judged.
    trace = SpanTrace(run.generation, game, start)
    # A Red, Blue or Yellow errand keeps its label only outside battle, so a wild battle on the way runs
    # under the pick behind the errand, and the row turns back to the errand after it. The errand's span
    # waits through the battle and goes on after it. A Yellow restock after Surf met three Safari Zone
    # battles on the walk to the Fuchsia Mart, and only the last of its four spans, the one at the
    # counter, counted.
    paused = None

    def close(done, how):
        spans[done[0]] += 1
        if not done[2]:
            wasted[done[0]] += done[1]
        trace.close(done[3], how)
    seeded = None  # The goal key the last reseed was for. Seeds follow goal keys, not rows.
    # The story milestones held when the policy first read them, so the run counts what it earned after.
    # Gold, Silver and Crystal note every milestone a checkpoint state holds before their story picks
    # the first goal. Red, Blue and Yellow start on a boot goal and read every milestone at once on
    # their first decision after it.
    held = None
    first = {}  # The frame into the run each milestone earned after ``held`` was first held.
    released = []
    # The shadow arbiter's picks, read only (planner design S3): frames by the kind it would have chosen.
    shadow = getattr(run.policy, 'shadow', None)
    would = Counter()
    # Run attempts the battle stance made and the ones that failed, per row (planner design S5).
    flees = defaultdict(Counter)
    counted = Counter(getattr(run.policy, 'flees', None) or {})
    while run.frame - start < args.frames:
        before = run.frame
        try:
            run.step(snapshot)
            # The stand-downs the step's count found.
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
        except Exception:  # A snapshot read can fail mid transition. The next one counts.
            current = None
        cards_now = _cards(run)
        goal = run.policy.goal
        if held is None and goal is not None and (run.generation == 2 or getattr(run.policy, 'completed', None)):
            held = story_milestones(run.policy)
        if held is not None:
            for milestone in story_milestones(run.policy):
                if milestone not in held:
                    first.setdefault(milestone, run.frame - start)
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
                # The read the span opens on stays with it, so a goal event can see a step before this one.
                span = [line, 0, False, trace.open(line, key, before, snapshot, cards), snapshot]
            monitor.start(line)
        found = _goal_events(key, snapshot, current, (cards, cards_now), getattr(run.policy, 'demand', None), span[4])
        # A held label reseeds on the goal it stands over, which a tree without the hold shows. A Gen I
        # development excursion stays the label on the steps between decisions (StrategicPolicy.step) and changes
        # no play, but reseeding on the label gave those steps other random numbers than the merge base's, and
        # the paired gate read that noise as waste. The frames stay under the label.
        held_pick = getattr(run.policy, 'held_pick', None)
        seed_key = held_pick.key if held_pick is not None else key
        if seeds is not None and seeded != seed_key:
            seeds.start(run, seed_key)
        seeded = seed_key
        spent = run.frame - before
        monitor.observe(line, spent, found)
        span[1] += spent
        trace.step(span[3], run.frame, spent, found, current, cards_now)
        # A span is found by a goal event, or when its own story objective, not done when it opened,
        # shows done inside it (docs/design/waste-measure.md, ruling A). The record keeps its events alone
        # as "progressed", so the rule before this one can be read back from the run file.
        span[2] = span[2] or bool(found) or span[3]['done'] is not None
        if shadow is not None:
            would[shadow.pick or 'none'] += spent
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
    if shadow is not None:
        result['shadow'] = {**shadow.summary(), 'frames_by_pick': dict(would)}
        # The decide pipeline's agreement with the chain in either generation, which the gate reports per rung.
        pipeline = shadow.point('pipeline') if hasattr(shadow, 'point') else None
        if pipeline is not None:
            result['pipeline'] = pipeline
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
    """Keep a stall the way the application does, with the shared capture that ``python -m pokesim.replay
    capture`` turns into a scenario. A stall noticed again in the same game minute after a reload gets its
    own folder."""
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
    """Every file in a folder by its SHA-1, so a ladder finds its clean cartridge whatever it is named."""
    return {hashlib.sha1(path.read_bytes()).hexdigest(): path for path in sorted(folder.iterdir())
            if path.is_file() and path.stat().st_size <= 0x800000}


class GateWatch:
    """Ends a gate run at its first stall: nothing achieved for ``quiet`` game minutes on a worker's quiet
    clock (scenarios.run_watch), one battle running ``battle`` game minutes, or a retry loop. The stall keeps a
    bundle under ``folder`` whose save from before is the rung itself, so the bundle replays the whole run."""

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
    """Play one rung for the gate. Each rung runs in its own process, since the cartridge and the share
    code pick the policy modules' tables at import."""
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
    audit = argparse.Namespace(rom=rom, state=state, frames=args.frames, out=args.out / 'run.json', data_root=data_root,
                               seed=args.seed, reseed_goals=True, lead_in=0, randomizer=code, fair_wild_dvs=None)
    result = run_one(audit, watch)
    summary = {'ladder': args.ladder.name, 'rung': args.rung, 'seed': args.seed, 'randomizer': code,
               'frames': result['frames'], 'errors': result['errors'], 'stall': watch.stall, **shares(result),
               'story': result['story'], 'invariants': result['invariants']}
    if result.get('pipeline') is not None:
        summary['pipeline'] = result['pipeline']
    (args.out / 'summary.json').write_text(json.dumps(summary, indent=1) + '\n', encoding='utf-8')
    return 0


def mean_result(runs):
    """One rung's gate result from its runs on several seeds: the mean errors, story milestones, wasted share
    and restock, heal and PC shares, how many runs stalled and the first stall, and every milestone a run
    earned, in the order the runs earned them. A failed run fails the rung."""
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
    pipelines = [run['pipeline'] for run in runs if run.get('pipeline')]
    if len(pipelines) == len(runs):
        result['pipeline'] = {field: sum(pipeline[field] for pipeline in pipelines)
                              for field in ('decisions', 'agreed', 'frames', 'frames_agreed')}
    counted = [run for run in runs if 'invariants' in run]   # A tree from before the counters has none.
    if counted:
        # Each counter's worst value over the seeds, as [value, key, seed], and every class a seed tripped.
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
    """How many of a result's runs stalled. A single run, or a baseline taken on one seed, counts its own stall."""
    return result.get('stalls', 1 if result.get('stall') else 0)


def milestones(result):
    """A result's story milestones a run, or None when it has no count."""
    if 'milestones' in result:
        return result['milestones']
    return None if result.get('story') is None else len(result['story'])


def reach(result, base):
    """1 when ``result`` earned more story milestones than the baseline, -1 fewer, 0 as many. A baseline
    or result without the count is level. The count ranks them, not the names, so two runs that earn
    the same number of Kanto badges in a different order are level."""
    earned, before = milestones(result), milestones(base)
    if earned is None or before is None:
        return 0
    return (earned > before) - (earned < before)


def compare(results, baseline, points=GATE_WASTE_POINTS, further=GATE_FURTHER_POINTS):
    """What a gate run did worse than the baseline: a run that failed, more stalls than the baseline had, more
    errors, fewer story milestones, or a wasted share up by more than ``points``. A rung that earned more
    milestones may rise by ``further``. A rung played on several seeds is judged on its runs together
    (``mean_result``). A tripped invariant counter fails a rung whatever its baseline. Other changes on a
    rung the baseline lacks are only reported."""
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
    """The results whose only problems are a wasted share up by more than ``points``, fewer story milestones
    than the baseline, or both, which the paired stage judges again. A stall, an error, a failed run or a
    tripped invariant counter never goes there. A rung past the baseline's story milestones keeps its own
    limit and is not among them."""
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
    """A run's wasted share and its restock, heal and PC shares, in percent of its frames, from its audit
    result. A PC visit is a box or party swap, a release from storage, or a Gen II collection step at the PC."""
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
    # Reported and never judged: the wasted share under the design note's bounded join, and the share of
    # frames in the open and paused spans, which neither rule judges. A run file from before has neither.
    if 'bounded' in result:
        found['bounded'] = round(100 * result['bounded']['wasted'] / whole, 2)
        found['unresolved'] = round(100 * result['unresolved'] / whole, 2)
    return found


def paired(pairs, points=GATE_PAIRED_POINTS):
    """The judgment on one rung's paired seeds, given as (seed, base waste, head waste): the mean, standard
    error and median of the head's difference in points, and whether the mean rose by at most ``points``.
    The mean is judged as it prints, to two places."""
    differences = [head - base for _, base, head in pairs]
    mean = round(statistics.fmean(differences), 2)
    error = statistics.stdev(differences) / len(differences) ** 0.5 if len(differences) > 1 else 0.0
    return {'pairs': [list(pair) for pair in pairs], 'mean': mean, 'error': round(error, 2),
            'median': round(statistics.median(differences), 2), 'passed': mean <= points}


def paired_milestones(pairs):
    """The judgment on one rung's story milestones on paired seeds, given as (seed, base count, head count):
    the mean, standard error and median of the head's difference, how many seeds gained and lost, and whether
    the mean is not below zero by more than its error. Judged as it prints, to two places."""
    verdict = paired(pairs)
    differences = [head - base for _, base, head in pairs]
    return dict(verdict, gained=sum(difference > 0 for difference in differences),
                lost=sum(difference < 0 for difference in differences), passed=verdict['mean'] >= -verdict['error'])


def agreement(results, bar=PIPELINE_BAR):
    """The decide pipeline's agreement with the old chain over gate rungs or scenario replays: the totals
    of decisions, agreed decisions, frames and agreed frames, and the names of the runs whose frames run
    under a goal both picked less than ``bar`` of the time. A switch PR states these numbers
    (docs/design/decide-pipeline.md, the switch bar)."""
    total = Counter()
    low = []
    for result in results:
        pipeline = result.get('pipeline')
        if not pipeline:
            continue
        for field in ('decisions', 'agreed', 'frames', 'frames_agreed'):
            total[field] += pipeline[field]
        if pipeline['frames_agreed'] < bar * pipeline['frames']:
            low.append(result.get('name') or f'{result["ladder"]}/{result["rung"]}')
    return dict(total), low


def share(part, whole):
    """``part`` as a percentage of ``whole``, or 100 when ``whole`` is zero."""
    return 100.0 * part / whole if whole else 100.0


def past_baseline(results, baseline, further=GATE_FURTHER_POINTS):
    """The rungs that passed with more story milestones than the baseline. Each asks for a reviewed
    rewrite of its baseline, which the gate never writes on its own."""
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
