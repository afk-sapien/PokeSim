"""The live trade preview never ends the trade it shows (issue #960)."""
import errno
import importlib
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

from PIL import Image
import pytest

from pokesim.interactions import link_worker, preview


def test_a_preview_the_page_holds_open_is_skipped_and_the_next_one_goes_out(tmp_path):
    """On Windows the game page reading the picture blocks its replacement. The trade goes on.

    Windows cannot replace a file another handle has open, and the page reads this file ten times
    a second while the trade runs. Elsewhere the replacement works even while it is open.
    """
    assert preview.publish(tmp_path, 'left', b'first')
    with open(tmp_path / 'left.jpg', 'rb') as reader:
        published = preview.publish(tmp_path, 'left', b'second')
        assert reader.read() == b'first'
    assert published is (sys.platform != 'win32')
    assert preview.publish(tmp_path, 'left', b'third')
    assert (tmp_path / 'left.jpg').read_bytes() == b'third'
    assert not (tmp_path / '.left.jpg.pending').exists()


def test_a_replacement_windows_refuses_drops_only_that_frame(tmp_path, monkeypatch):
    """What Windows does to the replacement when the page or a virus scan has the picture open."""
    assert preview.publish(tmp_path, 'right', b'first')

    def refused(source, target):
        raise PermissionError(errno.EACCES, 'Access is denied', str(source), 5, str(target))
    monkeypatch.setattr(preview.os, 'replace', refused)
    assert preview.publish(tmp_path, 'right', b'second') is False
    assert (tmp_path / 'right.jpg').read_bytes() == b'first'
    assert not (tmp_path / '.right.jpg.pending').exists()
    monkeypatch.undo()
    assert preview.publish(tmp_path, 'right', b'third')
    assert (tmp_path / 'right.jpg').read_bytes() == b'third'


@pytest.mark.parametrize('module', ['pokesim.interactions.link_worker', 'pokesim.gen2.link_worker',
                                    'pokesim.gen2.timecapsule_worker'])
@pytest.mark.parametrize('refused', [False, True])
def test_every_link_worker_publishes_both_sides_pictures(module, refused, tmp_path, monkeypatch):
    """Each worker's own session runs up to its first preview with stand-ins for the cartridges, and the
    page must then find a picture of each side at the path the worker reported. Where Windows refuses every
    replacement the worker still reports the step, since a refusal that got out would end the trade."""
    worker = importlib.import_module(module)

    class Ended(Exception):
        pass

    class Driver:
        def __init__(self, *args, **kwargs):
            self.publish = args[-2] if module.startswith('pokesim.gen2') else None

        def enter(self):
            if hasattr(self, 'preview'):
                self.preview('entering', 1)
                # The Time Capsule's Gen I game walks in alone, before either side has a picture.
                if not module.startswith('pokesim.gen2'):
                    raise Ended

        def snapshot(self, side):
            return SimpleNamespace(map=1, x=3, y=4)

        def run(self):
            self.publish({'sides': {'left-game': {}, 'right-game': {}}})
            raise Ended

    def side(spec, *args):
        return SimpleNamespace(spec=spec, counts={}, frame=0, sym=None, data=MagicMock(), build={}, attach=lambda number: None,
                               stop=lambda: None, pb=SimpleNamespace(memory=None, screen=SimpleNamespace(
                                   image=Image.new('RGBA', (160, 144), 'red' if spec.adventure_id == 'left-game' else 'blue'))))
    stand_ins = {
        'checked': lambda *args: None, 'CableSide': side, 'TimeCapsuleSide': side, 'CableDriver': Driver, 'MixedDriver': Driver,
        'party': lambda *args: ['mon'], 'boxed_inventory': MagicMock(), 'individual_key': lambda mon: mon,
        'BUILDS': MagicMock(), 'GameData': MagicMock(), 'read_snapshot': MagicMock(), 'Memory': MagicMock(),
        'unlocked': MagicMock(), 'compatible': MagicMock(), 'gen1': MagicMock(), 'gen2': MagicMock()}
    if module.endswith('timecapsule_worker'):
        games = iter((1, 2))
        stand_ins['identify'] = lambda rom: SimpleNamespace(generation=next(games), version='gold')
    for name, value in stand_ins.items():
        if hasattr(worker, name):
            monkeypatch.setattr(worker, name, value)
    rom = tmp_path / 'game.gb'
    rom.write_bytes(b'not a cartridge')
    plan = link_worker.CableSessionPlan('trade', 'first', *(
        link_worker.CableParticipant(name, str(rom), str(rom), game_data_dir=str(tmp_path)) for name in ('left-game', 'right-game')))
    if refused:
        def replace(source, target, **kwargs):
            raise PermissionError(errno.EACCES, 'Access is denied', str(source), 5, str(target))
        monkeypatch.setattr(preview.os, 'replace', replace)
        monkeypatch.setattr(preview.os, 'rename', replace)
    sent = []
    with pytest.raises(Ended):
        worker.run_session(plan, tmp_path / 'out', progress=sent.append)
    if module.endswith('timecapsule_worker'):
        # The app ends a session that sends no reports, so the walk in must report too.
        assert sent[0] == {'phase': 'entering', 'steps': 1, 'sides': {}}
    if refused:
        assert set(sent[-1]['sides']) == {'left-game', 'right-game'}
        assert not list((tmp_path / 'out').glob('*.jpg*'))
        return
    red, blue = (Image.open(sent[-1]['sides'][name]['preview_path']).convert('RGB').getpixel((80, 72))
                 for name in ('left-game', 'right-game'))
    assert red[0] > 200 > 50 > red[2] and blue[2] > 200 > 50 > blue[0]
    assert not list((tmp_path / 'out').glob('.*.pending'))
