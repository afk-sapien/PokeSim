"""A wild Ditto that used Transform shows the copied species and DVs, but a throw catches a Ditto with its own DVs."""
from types import SimpleNamespace

from battle_fakes import reading

RAIKOU, ENTEI, DITTO = 243, 244, 132


def policy_for(data):
    from pokesim.gen2.policy import Policy
    policy = Policy(data)
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key())
    policy.needed_move = lambda snapshot: 0
    policy.remedy = lambda *args, **kwargs: False
    return policy


def meeting(data, owned, balls, hp=60):
    # The lead is a Raikou, so the Ditto's Transform writes 243 where the snapshot reads the wild species.
    lead = SimpleNamespace(species=RAIKOU, level=50, moves=(84, 0, 0, 0), pp=(30, 0, 0, 0), held_item=0,
                           stats=(160, 100, 90, 130, 110, 100), hp=160, max_hp=160, status=0, egg=False)
    return SimpleNamespace(party=(lead,), stored=(), text='FIGHT', tiles=(), map=data.map_ids['ROUTE_34'], in_battle=1,
                           enemy_species=RAIKOU, enemy_level=20, enemy_hp=hp, enemy_max_hp=60, owned=set(owned),
                           can_catch=True, badges=65535, money=10000, pockets={'balls': balls},
                           box_counts=(0,) * 14, active_box=0,
                           roamers=({'species': ENTEI, 'map': next(iter(data.maps))},),
                           enemy_shiny=False, bug_contest=False, event=lambda name: False)


def transformed_memory():
    flags = {'wEnemySubStatus5': 0x08}  # SUBSTATUS_TRANSFORMED
    return SimpleNamespace(byte=lambda name: flags.get(name, 0), read=lambda name, size: bytes(size))


def test_a_transformed_ditto_is_not_thrown_the_master_ball(real_data):
    policy = policy_for(real_data)
    master, ultra = real_data.items['MASTER_BALL'], real_data.items['ULTRA_BALL']
    snapshot = meeting(real_data, owned={RAIKOU}, balls=[(master, 1), (ultra, 20)], hp=3)
    mem = transformed_memory()
    reading(policy, mem)
    assert policy.reads.enemy.transformed
    assert policy.ball_labels(snapshot)[0] != 'MASTER BALL'
    assert policy.battle(snapshot, mem).button != ('Throw', master)


def test_the_keep_rule_judges_the_ditto_by_its_own_dvs(real_data, monkeypatch):
    from pokesim import pcvalue
    from pokesim.gen2 import postgame, release
    policy = policy_for(real_data)
    policy.capture_move = lambda *args, **kwargs: None
    seen, rolled = [], []
    monkeypatch.setattr(release, 'keeps_another',
                        lambda policy, snapshot, dex, level=5, dvs=None: seen.append((dex, dvs)) and False)
    monkeypatch.setattr(release, 'catch_worth', lambda policy, snapshot, dex, dvs=None: rolled.append(
        (dex, dvs)) or pcvalue.Worth(False, pcvalue.SPARE, 0.5))
    monkeypatch.setattr(postgame, 'quality_species', lambda policy: DITTO)
    snapshot = meeting(real_data, owned={RAIKOU, DITTO}, balls=[(real_data.items['ULTRA_BALL'], 20)])
    mem = transformed_memory()
    reading(policy, mem)
    # The shown bytes are the copied lead's, and wEnemyBackupDVs holds what a caught Ditto keeps.
    policy.reads.enemy.dvs = (0, 0, 0, 0, 0)
    policy.reads.enemy.shown_dvs = b'\xff\xff'
    policy.battle(snapshot, mem)
    assert seen and seen[0] == (DITTO, (0, 0, 0, 0, 0))
    assert rolled == [(DITTO, (0, 0, 0, 0, 0))]


class Cartridge:
    """Memory with ``values`` at the cartridge's own addresses and zeros elsewhere."""

    def __init__(self, data, values):
        self.bytes = {}
        for name, raw in values.items():
            bank, address = data.symbols[name]
            self.bytes.update({(bank, address + index): value for index, value in enumerate(raw)})

    def __getitem__(self, key):
        bank, where = key
        if isinstance(where, slice):
            return [self.bytes.get((bank, address), 0) for address in range(where.start, where.stop)]
        return self.bytes.get((bank, where), 0)


def test_the_catch_reserve_and_request_rules_read_the_dvs_the_cartridge_backs_up(real_data, monkeypatch):
    from pokesim import pcvalue
    from pokesim.gen2 import postgame, release, requests
    from pokesim.gen2.policy.battle import foe_attacker
    from pokesim.gen2.policy.reads import Reads
    monkeypatch.setattr(postgame, 'quality_species', lambda policy: DITTO)
    own, copied = (15, 1, 3, 5, 7), b'\xff\xff'
    foe = bytes((RAIKOU, 0, 84, 0, 0, 0)) + copied + bytes(24)
    policy = policy_for(real_data)
    policy.capture_move = lambda *args, **kwargs: None
    policy.reads = Reads(Cartridge(real_data, {'wBattleMode': [1], 'wEnemySubStatus5': [8], 'wEnemyMon': foe,
                                               'wEnemyBackupDVs': b'\x13\x57'}), real_data.game)
    assert (policy.reads.enemy.dvs, policy.reads.enemy.shown_dvs) == (own, copied)
    # Its Hidden Power hits by the copied ones.
    assert foe_attacker(meeting(real_data, owned=(), balls=[]), policy.reads.enemy).dvs == (15,) * 5
    kept, reserved = [], []
    monkeypatch.setattr(release, 'keeps_another', lambda policy, snapshot, dex, level=5, dvs=None: kept.append(dvs) and False)
    monkeypatch.setattr(release, 'catch_worth', lambda policy, snapshot, dex, dvs=None: kept.append(dvs) or pcvalue.Worth(
        False, pcvalue.SPARE, 0.5))
    monkeypatch.setattr(release, 'reserve_allows', lambda policy, snapshot, dex, dvs=None: reserved.append(dvs()) or False)
    balls = [(real_data.items['ULTRA_BALL'], 20)]
    for owned in ({RAIKOU, DITTO}, {RAIKOU}):
        policy.battle(meeting(real_data, owned=owned, balls=balls), transformed_memory())
    assert set(kept) == {own} and set(reserved) == {own}
    monkeypatch.setattr(requests, 'hunting', lambda policy: SimpleNamespace(target={'species': DITTO, 'success': 'dvs', 'rating': 4}))
    assert requests.match(policy, meeting(real_data, owned={DITTO}, balls=balls)) is None
