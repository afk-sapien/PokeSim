"""Copy stopped legacy adventures without changing their source."""
from __future__ import annotations

from contextlib import closing

import json
from pathlib import Path
import shutil
import tempfile

from ..runtime.simulation import AdventureLock
from .registry import identifier
from .backup import extract_archive, refusal
from .deletion import deleted_if_cut_off
from ..state import schema
from .errors import Conflict

# Shown on the Library card of an adventure imported alone after it had traded.
BLOCKED_REASON = ('Trading is off: this adventure had traded before it was imported on its own, so a new '
                  'trade could copy or lose a Pokémon. It still plays. To trade again, import it together with '
                  'the adventure it traded with (pokesim import-pair).')


def import_directory(manager, source, *, rom=None, name=None, stopped=False, owner=None):
    source = Path(source).resolve()
    if not stopped:
        raise Conflict('Confirm the old service is stopped before importing its directory')
    desktop = (source / 'adventure' / 'pokesim.sqlite').is_file()
    data = source / 'adventure' if desktop else source
    if not (data / 'pokesim.sqlite').is_file():
        raise Conflict('Choose a desktop adventure folder or a legacy data folder with pokesim.sqlite')
    rom = Path(rom).resolve() if rom else source / 'rom.gb'
    if not rom.is_file():
        raise Conflict('The import needs its original ROM file')
    with manager.maintenance, AdventureLock(data):
        if manager.suspended:
            raise Conflict('Another maintenance operation is running')
        manager.suspended = True
        try:
            with closing(schema.connect(data / 'pokesim.sqlite', read_only=True)) as db:
                values = {row[0]: json.loads(row[1]) for row in db.execute('SELECT k,v FROM kv')}
                if values.get('trade_hold'):
                    raise Conflict('Resolve the old coordinator transaction before importing')
                trading_blocked = bool(values.get('trade_barrier'))
            starter = 'random'
            if desktop and (source / 'settings.json').is_file():
                starter = json.loads((source / 'settings.json').read_text(encoding='utf-8')).get('starter', starter)
            owner = owner or manager.default_owner()
            asset = manager.assets.install_rom(rom.read_bytes(), owner)
            settings = manager.validate_adventure_settings({'starter': starter})
            aid_request = identifier()
            # Inside the application folder, not /tmp, which the container caps at 256 MB.
            with tempfile.TemporaryDirectory(prefix='.pokesim-import-', dir=manager.root) as temporary:
                stage = Path(temporary) / 'adventure'
                shutil.copytree(data, stage, ignore=shutil.ignore_patterns('runtime.lock', 'desktop.lock'))
                if not schema.intact(stage / 'pokesim.sqlite'):
                    raise Conflict('The copied adventure database failed validation')
                from ..checkpoints import CheckpointStore
                checkpoints = CheckpointStore(stage / 'states')
                for path in checkpoints.autosaves():
                    checkpoints.checkpoint_metadata(path)
                adventure = manager.registry.create(name or source.name, asset['id'], settings, aid_request,
                                                    owner=owner)
                target = manager.root / 'adventures' / adventure['id']
                # A process killed during the copy leaves the row and part of the files. The next
                # start deletes both, so a retried Load makes one copy, not a second.
                with deleted_if_cut_off(manager, adventure['id']):
                    try:
                        shutil.copytree(stage, target, dirs_exist_ok=True)
                    except Exception as error:
                        manager.registry.transition(adventure['id'], 'failed', f'its import did not copy: {error}',
                                                    error='Import failed: ' + refusal(error))
                        raise
                    return manager.registry.update(adventure['id'], provenance={
                        'imported_from': source.name, 'legacy_trade_barrier': values.get('trade_barrier'),
                        'trading_blocked': trading_blocked,
                        'reason': BLOCKED_REASON if trading_blocked else None})
        finally:
            manager.suspended = False


def import_archive(manager, archive, owner=None):
    # Up to 2 GB is extracted here, which will not fit the container's 256 MB /tmp.
    with tempfile.TemporaryDirectory(prefix='.pokesim-import-', dir=manager.root) as temporary:
        root = extract_archive(archive, temporary, max_expanded=2 * 1024**3)
        if (root / 'backup.json').is_file():
            raise Conflict('This is a whole-application backup. Restore it to a new directory with pokesim restore.')
        if not (root / 'rom.gb').is_file():
            raise Conflict('A legacy import archive must include rom.gb and its adventure data')
        return import_directory(manager, root, name='Imported adventure', stopped=True, owner=owner)
