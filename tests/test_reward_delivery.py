import hashlib
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim.runtime.reward_delivery import BARRIER, PENDING, deliver, recover_storage, select_reward
from pokesim.store import Store
from pokesim import rewards
from pokesim.state import claims
from test_events import snap
from test_strategy import flags


@pytest.mark.parametrize('progress', [
    {'hall_of_fame_count': 1},
    {'event_flags': flags('EVENT_BEAT_CHAMPION_RIVAL')},
])
def test_enabling_mew_after_the_milestone_grants_the_missed_event(progress):
    state = snap(**progress)
    claim = (1, 153, 'stable:1')
    assert select_reward(state, None, 100, False) is None
    selected = select_reward(state, claim, 100, False, mew_event=True, seed=7)
    assert selected[:3] == ('mew_event', None, 21)


def test_mew_requires_champion_and_never_reissues_after_ownership_or_receipt():
    assert select_reward(snap(), None, 0, False, mew_event=True) is None
    champion = snap(hall_of_fame_count=10)
    assert select_reward(champion, None, 0, 'delivered-before', mew_event=True) is None
    assert select_reward(replace(champion, owned=frozenset({1, 151})), None, 0, False,
                         mew_event=True) is None


def test_league_backlog_continues_after_mew_or_when_event_is_disabled(tmp_path):
    store = Store(tmp_path)
    try:
        with store.transaction() as db:
            rewards.open_claims(db, 'stable', 100)
            for number in (1, 2):
                rewards.settle(db, f'stable:{number}', claims.DELIVERED)
            claim = rewards.next_claim(db)
    finally:
        store.close()
    champion = snap(hall_of_fame_count=100)
    for received, enabled in [(False, False), ('delivered-before', True)]:
        selected = select_reward(champion, claim, 100, received, mew_event=enabled)
        assert selected[0:2] == ('league_reward', 3)


@pytest.mark.parametrize('changes', [
    {'in_battle': 1}, {'textbox': True}, {'start_menu': True}, {'box_counts': (20,) * 12},
    # The last free place, with a full party.
    {'box_counts': (20,) * 11 + (19,), 'party': snap().party[:1] * 6},
])
def test_retroactive_mew_waits_for_safe_play_and_storage(tmp_path, monkeypatch, changes):
    from pokesim import ram
    from pokesim.policies.strategic import StrategicPolicy
    store = Store(tmp_path)
    state = snap(hall_of_fame_count=10, **changes)
    monkeypatch.setattr(ram, 'read_snapshot', lambda *_: state)
    emu = SimpleNamespace(store=store, paused=False, manual_mode=False, policy=StrategicPolicy(7),
                          pb=SimpleNamespace(memory=None), frame=100, adventure_seed=7)
    try:
        assert deliver(emu, mew_event=True, league_rewards=True) is None
        assert store.get(PENDING) is None
    finally:
        store.close()


def committed(store, *, raw=b'committed-checkpoint'):
    identifier = 'reward-1'
    directory = store.dir / 'custom-rewards' / identifier
    directory.mkdir(parents=True)
    (directory / 'result.state').write_bytes(raw)
    record = {'id': identifier, 'decision': 'COMMIT', 'phase': 'committed',
              'sha256': hashlib.sha256(raw).hexdigest(), 'trade_id': 'trade-previous',
              'metadata': {'format': 1, 'sha256': hashlib.sha256(raw).hexdigest(),
                           'reward_id': identifier, 'trade_id': 'trade-previous',
                           'policy_state': {}, 'run_memory': {}}}
    store.set(PENDING, record)
    store.set(BARRIER, identifier)
    store.set('trade_barrier', 'trade-previous')
    with store.transaction() as db:
        rewards.save(db, {'seed': 'stable', 'observed': 3, 'version': rewards.VERSION})
        rewards.open_claims(db, 'stable', 3)
        rewards.settle(db, 'stable:1', claims.DELIVERED)
    return record


def test_committed_reward_recovers_once_and_preserves_high_water(tmp_path):
    store = Store(tmp_path)
    try:
        committed(store)
        path = recover_storage(store)
        assert path.read_bytes() == b'committed-checkpoint'
        assert store.checkpoint_metadata(path)['reward_id'] == 'reward-1'
        assert store.get(PENDING)['phase'] == 'complete'
        assert rewards.status(store) == {'earned': 3, 'delivered': 1, 'declined': 0, 'pending': 2,
                                         'wins': 3, 'unlocks': []}
        path.unlink()
        # Completion must not recreate a superseded checkpoint after later play.
        assert recover_storage(store) is None
        assert not path.exists()
    finally:
        store.close()


def test_precommit_stage_never_becomes_a_startup_checkpoint(tmp_path):
    store = Store(tmp_path)
    try:
        record = committed(store)
        store.set(PENDING, {**record, 'decision': None, 'phase': 'staged'})
        assert recover_storage(store) is None
        assert not store.autosaves()
        assert store.get(PENDING) is None
    finally:
        store.close()


def test_reward_recovery_refuses_corruption_and_newer_trade(tmp_path):
    store = Store(tmp_path)
    try:
        committed(store)
        store.set('trade_barrier', 'newer-trade')
        with pytest.raises(ValueError, match='newer trade'):
            recover_storage(store)
        store.set('trade_barrier', 'trade-previous')
        (tmp_path / 'custom-rewards' / 'reward-1' / 'result.state').write_bytes(b'broken')
        with pytest.raises(ValueError, match='verification'):
            recover_storage(store)
        assert not store.autosaves()
        assert store.get(PENDING)['phase'] == 'committed'
    finally:
        store.close()


@pytest.mark.parametrize('kind', ['league_reward', 'mew_event', 'mew_return'])
@pytest.mark.parametrize('fail_receipt', [False, True])
def test_delivery_counts_gift_atomically_with_ownership(tmp_path, monkeypatch, fail_receipt, kind):
    import sqlite3
    from pokesim import ram
    from pokesim.catches import CatchTracker, SUPPORTED, status
    from pokesim.runtime import reward_delivery
    from test_trade_save import Memory, populate

    store = Store(tmp_path)
    try:
        CatchTracker(store, sorted(SUPPORTED)[0])
        rewards.earn(store, 1)
        before = snap(hall_of_fame_count=1, box_counts=(0,) * 12)
        memory = populate(Memory(), contents=())
        clone_memory = populate(Memory(), contents=())
        species = rewards.next_claim(store.db)[1] if kind == 'league_reward' else 21
        if kind == 'mew_return':
            from pokesim import mew_returns
            from pokesim.legendary_returns import STEPS
            store.set('pokesim-mew-v1', 'previous-Mew')
            store.set(STEPS, {'available': True, 'total': 1000000})
            store.set(mew_returns.KEY, {'interval': 1000000, 'next_at': 1000000, 'armed_after_win': 0})
            mew_returns.earn(store)
        from pokesim.strategy_data import SPECIES
        after = replace(before, box_counts=(1,) + (0,) * 11, owned=before.owned | {SPECIES[species]['dex']})
        monkeypatch.setattr(ram, 'read_snapshot', lambda mem, _: before if mem is memory else after)
        clone = SimpleNamespace(memory=clone_memory, load_state=lambda _: None,
                                save_state=lambda stream: stream.write(b'reward-checkpoint'), stop=lambda **_: None)
        monkeypatch.setattr(store, 'latest_state', lambda: tmp_path / 'source.state')
        monkeypatch.setattr(store, 'checkpoint_metadata', lambda _: {'run_memory': {}})
        emu = SimpleNamespace(store=store, paused=False, manual_mode=False, pb=SimpleNamespace(memory=memory),
                              frame=100, _state_bytes=lambda: b'source', _autosave=lambda: None,
                              _boot=lambda: clone, _load_state_file=lambda _: None,
                              policy=SimpleNamespace(on_restore=lambda: None), input_epoch=0, adventure_seed=7)
        if fail_receipt:
            store.db.execute("CREATE TRIGGER reject_gift BEFORE INSERT ON capture_receipts "
                             "BEGIN SELECT RAISE(ABORT, 'receipt failed')" + chr(59) + " END")
            with pytest.raises(sqlite3.IntegrityError, match='receipt failed'):
                deliver(emu, league_rewards=kind == 'league_reward', mew_event=kind != 'league_reward')
            assert rewards.status(store)['delivered'] == 0
            assert status(store)['total'] == 0
            assert store.events() == []
            assert store.get(PENDING)['decision'] is None
            if kind == 'mew_return':
                assert mew_returns.ready(store)
        else:
            result = deliver(emu, league_rewards=kind == 'league_reward', mew_event=kind != 'league_reward')
            assert result['decision'] == 'COMMIT'
            assert rewards.status(store)['delivered'] == (1 if kind == 'league_reward' else 0)
            if kind == 'mew_return':
                assert not mew_returns.ready(store)
                assert store.get(mew_returns.KEY)['next_at'] == 2000000
                assert mew_returns.status(store)['delivered'] == 1
            assert status(store)['counts'] == {str(SPECIES[species]['dex']): 1}
            assert reward_delivery.recover_storage(store) is None
            CatchTracker(store, sorted(SUPPORTED)[0])
            assert status(store)['total'] == 1
    finally:
        store.close()


def gift_rows(slot, status='spare'):
    """The PC rated with a Pidgey gift at ``slot`` that the rating calls ``status``: spare, kept or floor."""
    from pokesim.pcvalue import Entry, Inputs, rate
    copy = lambda at, level, dvs: Entry(at, (16, 0), '#16', level, dvs=dvs, stat_exp=(0,) * 5)  # noqa: E731
    gift = copy(slot, 5, (8,) * 5)
    rows = rate([gift] if status == 'floor' else [copy((5, 0), 50, (15,) * 5), gift],
                Inputs(demand={16: 2}) if status == 'kept' else Inputs())
    assert next(row for row in rows if row.entry is gift).status == status
    return rows


def spare_at(slot):
    """A policy whose PC rating calls the Pokémon at ``slot`` a spare."""
    rows = gift_rows(slot)
    return SimpleNamespace(on_restore=lambda: None, pc_rated=lambda *_, **__: rows)


@pytest.mark.parametrize('shiny', [False, True])
def test_a_league_gift_the_pc_would_release_is_settled_without_sending_it(tmp_path, monkeypatch, shiny):
    from pokesim import ram
    from test_trade_save import Memory, populate

    store = Store(tmp_path)
    try:
        rewards.earn(store, 1)
        before = snap(hall_of_fame_count=1, box_counts=(0,) * 12)
        memory = populate(Memory(), contents=())
        species = rewards.next_claim(store.db)[1]
        from pokesim.strategy_data import SPECIES
        after = replace(before, box_counts=(1,) + (0,) * 11, owned=before.owned | {SPECIES[species]['dex']},
                        stored_pokemon=((0, species, 5, 'GIFT'),))
        monkeypatch.setattr(ram, 'read_snapshot', lambda mem, _: before if mem is memory else after)
        clone = SimpleNamespace(memory=populate(Memory(), contents=()), load_state=lambda _: None,
                                save_state=lambda stream: stream.write(b'reward-checkpoint'), stop=lambda **_: None)
        saves = []
        emu = SimpleNamespace(store=store, paused=False, manual_mode=False, pb=SimpleNamespace(memory=memory),
                              frame=100, _state_bytes=lambda: b'source', _autosave=lambda: saves.append(1),
                              _boot=lambda: clone, _load_state_file=lambda _: None, adventure_seed=7,
                              policy=spare_at((0, 0)), input_epoch=0)
        monkeypatch.setattr(rewards, 'staged_shiny', lambda *_: shiny)
        if shiny:
            # A shiny gift goes on to be sent, even though the PC calls it a spare.
            def sent(_stream):
                raise LookupError('sent')
            clone.save_state = sent
            with pytest.raises(LookupError, match='sent'):
                deliver(emu, league_rewards=True)
            assert rewards.status(store)['declined'] == 0
            return
        assert deliver(emu, league_rewards=True) is None
        found = rewards.status(store)
        assert (found['declined'], found['pending']) == (1, 0)
        assert claims.rows(store.db, rewards.SOURCE)[0]['reasons']
        assert store.events() == [] and store.get(PENDING) is None and saves == []
        assert deliver(emu, league_rewards=True) is None
    finally:
        store.close()


def test_a_gen2_league_gift_the_pc_would_release_is_settled_without_sending_it(tmp_path, monkeypatch):
    import random
    from pokesim import config
    from pokesim.gen2 import rewards as gen2_rewards

    store = Store(tmp_path)
    try:
        rewards.earn(store, 1)
        species = random.Random(f'{rewards.ledger(store.db)["seed"]}:1').choice((152, 155, 158))
        assert rewards.next_claim(store.db, 2)[1] == species
        before = SimpleNamespace(valid=True, started=True, in_battle=False, tiles=[''] * 18, party=(), badges=0,
                                 items=(), event_flags=b'', owned=frozenset(), stored=(), box_counts=(0,) * 14,
                                 hall_of_fame_count=1, map_name='Goldenrod Pokémon Center')
        gift = SimpleNamespace(box=0, position=0, shiny=False)
        after = SimpleNamespace(**{**vars(before), 'owned': frozenset({species}), 'stored': (gift,),
                                   'box_counts': (1,) + (0,) * 13})
        clone = SimpleNamespace(memory='clone', stop=lambda **_: None)
        monkeypatch.setattr(config, 'LEAGUE_REWARDS', True, raising=False)
        monkeypatch.setattr(config, 'MEW_EVENT', False, raising=False)
        monkeypatch.setattr(gen2_rewards, 'read_snapshot', lambda mem, *_: after if mem == 'clone' else before)
        monkeypatch.setattr(gen2_rewards, 'Memory', lambda *_: SimpleNamespace(byte=lambda _: 0))
        monkeypatch.setattr(gen2_rewards, 'clone_emulator', lambda _: clone)
        monkeypatch.setattr(gen2_rewards, 'gift', lambda *_: None)
        saves = []
        policy = spare_at((0, 0))
        policy.menu = None
        emu = SimpleNamespace(store=store, paused=False, manual_mode=False, preparation=None, policy=policy,
                              pb=SimpleNamespace(memory='live'), data=None, frame=100, _autosave=lambda: saves.append(1))
        assert gen2_rewards.deliver(emu) is None
        found = rewards.status(store)
        assert (found['declined'], found['pending']) == (1, 0)
        assert store.events() == [] and store.get(PENDING) is None and saves == []
    finally:
        store.close()


@pytest.mark.parametrize(('status', 'free', 'refused'), [
    ('spare', 100, True), ('kept', 100, False), ('kept', 3, True), ('floor', 3, False)])
def test_a_league_gift_short_of_the_best_copy_is_refused_when_the_pc_needs_room(status, free, refused):
    from pokesim import rewards
    rows = gift_rows((1, 1), status)
    policy = SimpleNamespace(pc_rated=lambda *_, **__: rows)
    counts = [20] * 12
    for index in range(12):
        take = min(free, 20)
        counts[index] -= take
        free -= take
    assert bool(rewards.refusal(policy, SimpleNamespace(box_counts=tuple(counts)), (1, 1), 'seed:1')) is refused
    assert rewards.refusal(policy, SimpleNamespace(box_counts=tuple(counts)), (2, 1), 'seed:1') == ''


@pytest.mark.parametrize('generation', [1, 2])
def test_a_staged_league_gift_is_rated_as_a_reward_not_a_traded_copy(generation, monkeypatch):
    from pokesim import rewards
    from pokesim.gen2 import release
    staged = rewards.staged_mark('seed:1', generation)
    seen = []

    def rate(_policy, _snapshot, marks=frozenset()):
        seen.append(marks)
        return gift_rows((1, 1))

    hook = lambda: frozenset({('old', ())})  # noqa: E731
    policy = SimpleNamespace(league_marks=hook)
    if generation == 1:
        policy.pc_rated = lambda snapshot, marks=frozenset(): rate(policy, snapshot, marks)
    else:
        monkeypatch.setattr(release, 'release_rated', rate)
    assert rewards.refusal(policy, SimpleNamespace(box_counts=(0,) * 12), (1, 1), 'seed:1', generation)
    # The mark goes to the rating, and the shared hook other readers use is never touched.
    assert seen == [frozenset({staged})] and policy.league_marks is hook


def test_a_shiny_gen1_league_gift_is_always_sent():
    from pokesim import rewards
    from pokesim.shiny import shiny_bytes
    seeds = [f'seed:{index}' for index in range(20000)]
    shiny = next(seed for seed in seeds if rewards.staged_shiny(seed))
    _, first, second = rewards._draw(shiny, 1)
    assert shiny_bytes(bytes((first, second)))
    assert not rewards.staged_shiny(next(seed for seed in seeds if seed != shiny))


@pytest.mark.parametrize('counts', [(20,) * 12, (2,) + (0,) * 11])
def test_the_real_gen1_pc_rating_refuses_a_weak_gift_and_keeps_the_best_copy(counts):
    """The tests above stub pc_rated. This one rates with the policy the worker plays."""
    from pokesim import rewards
    from pokesim.policies.strategic import StrategicPolicy
    from test_release_origins import best_and, snapshot as gen1_snapshot, stored
    weak = stored(1, dvs=(2,) * 5)
    s = gen1_snapshot(best_and(weak), box_counts=counts)
    policy = StrategicPolicy(7)
    assert rewards.refusal(policy, s, (0, 1), 'seed:1')
    assert rewards.refusal(policy, s, (0, 0), 'seed:1') == ''


def gen2_gift_run(tmp_path, monkeypatch, store, kind, stored=()):
    """A Gen II emulator at a safe point with empty boxes. The live cartridge reads ``stored`` and
    the clone reads one new Pokémon in box 1."""
    from pokesim import config
    from pokesim.gen2 import rewards as gen2_rewards
    claim = rewards.next_claim(store.db, 2)
    species = claim[1] if kind == 'league_reward' else 151
    before = SimpleNamespace(valid=True, started=True, in_battle=False, tiles=[''] * 18, box_counts=(0,) * 14,
                             hall_of_fame_count=1, owned=frozenset(), party=(), stored=tuple(stored), badges=0,
                             items=(), event_flags=frozenset(), map_name='Route 29')
    new = SimpleNamespace(box=0, position=len(stored), species=species, shiny=False, trainer_id=1, dvs=(1, 2, 3, 4))
    after = SimpleNamespace(**{**vars(before), 'owned': frozenset({species}), 'stored': (*stored, new)})
    clone = SimpleNamespace(memory='clone', save_state=lambda stream: stream.write(b'gen2-reward'),
                            stop=lambda **_: None)
    monkeypatch.setattr(config, 'LEAGUE_REWARDS', kind == 'league_reward', raising=False)
    monkeypatch.setattr(config, 'MEW_EVENT', kind == 'mew_event', raising=False)
    monkeypatch.setattr(gen2_rewards, 'read_snapshot', lambda memory, *_: before if memory == 'live' else after)
    monkeypatch.setattr(gen2_rewards, 'Memory', lambda *_: SimpleNamespace(byte=lambda _: 0))
    monkeypatch.setattr(gen2_rewards, 'gift', lambda *_: None)
    monkeypatch.setattr(gen2_rewards, 'clone_emulator', lambda _: clone)
    monkeypatch.setattr(store, 'checkpoint_metadata', lambda _: {'run_memory': {}})
    loads = []
    emu = SimpleNamespace(store=store, paused=False, manual_mode=False, preparation=None,
                          policy=SimpleNamespace(menu=None, pc_rated=lambda *_, **__: ()),
                          pb=SimpleNamespace(memory='live'), data=SimpleNamespace(species={species: {'name': 'GIFT'}}),
                          frame=100, _autosave=lambda: tmp_path / 'source.state', _load_state_file=loads.append,
                          adventure_seed=7)
    return emu, loads


@pytest.mark.parametrize('kind', ['league_reward', 'mew_event'])
def test_a_gen2_gift_takes_the_same_staged_and_committed_steps_as_gen1(tmp_path, monkeypatch, kind):
    from pokesim.gen2 import rewards as gen2_rewards
    store = Store(tmp_path)
    try:
        rewards.earn(store, 1)
        emu, loads = gen2_gift_run(tmp_path, monkeypatch, store, kind)
        result = gen2_rewards.deliver(emu)
        assert (result['kind'], result['phase'], result['decision']) == (kind, 'complete', 'COMMIT')
        assert store.get(PENDING)['phase'] == 'complete'
        assert store.get(BARRIER) == result['id']
        assert [path.name for path in loads] == [f"auto-v1-reward-{result['id']}.state"]
        assert loads[0].read_bytes() == b'gen2-reward'
        assert rewards.status(store)['delivered'] == (1 if kind == 'league_reward' else 0)
        assert store.get(gen2_rewards.MYTHICAL) == (result['id'] if kind == 'mew_event' else None)
        assert [event['title'] for event in store.events()] == [gen2_rewards.gift_title('GIFT')]
        assert recover_storage(store) is None
        assert gen2_rewards.deliver(emu) is None
        assert len(loads) == 1
    finally:
        store.close()


def test_a_reopened_gen2_gift_the_pc_still_holds_settles_before_any_write(tmp_path, monkeypatch):
    from pokesim.gen2 import rewards as gen2_rewards
    store = Store(tmp_path)
    try:
        rewards.earn(store, 1)
        seed = rewards.next_claim(store.db, 2)[2]
        trainer, first, second = rewards._draw(seed, 2)
        kept = SimpleNamespace(box=0, position=0, species=152, shiny=False, trainer_id=trainer,
                               dvs=(first >> 4, first & 15, second >> 4, second & 15))
        emu, loads = gen2_gift_run(tmp_path, monkeypatch, store, 'league_reward', stored=(kept,))
        monkeypatch.setattr(gen2_rewards, 'clone_emulator', lambda _: pytest.fail('A held gift was written again'))
        assert gen2_rewards.deliver(emu) is None
        found = rewards.status(store)
        assert (found['delivered'], found['pending']) == (1, 0)
        assert store.get(PENDING) is None and loads == [] and store.events() == []
    finally:
        store.close()
