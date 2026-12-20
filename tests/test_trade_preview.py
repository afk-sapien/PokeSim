"""The live trade preview never ends the trade it shows (issue #960)."""
import errno
import os
import sys

import pytest

from pokesim.interactions import preview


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
    monkeypatch.setattr(preview.os, 'replace', os.replace)
    assert preview.publish(tmp_path, 'right', b'third')
    assert (tmp_path / 'right.jpg').read_bytes() == b'third'


@pytest.mark.parametrize('module', ['pokesim.interactions.link_worker', 'pokesim.gen2.link_worker',
                                    'pokesim.gen2.timecapsule_worker'])
def test_every_link_worker_publishes_its_preview_the_same_way(module):
    import importlib
    import inspect
    worker = importlib.import_module(module)
    assert worker.publish_preview is preview.publish
    assert '.jpg.pending' not in inspect.getsource(worker)
