"""Library routes for backups and the archives a Library takes in."""
import asyncio
import os
import shutil
import time

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse

from ..request_body import after_body, json_body
from .registry import identifier, validate_id


def install(app, manager, access):
    owner_of = access.owner_of

    @app.get('/api/v1/backups')
    def backups():
        directory = manager.root / 'backups'
        rows = []
        for path in directory.glob('*.zip'):
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            rows.append({'id': path.stem, 'path': str(path), 'created_at': stat.st_mtime,
                         'size_bytes': stat.st_size})
        return {'backups': sorted(rows, key=lambda row: (row['created_at'], row['id']), reverse=True)}

    @app.delete('/api/v1/backups/{bid}')
    def delete_backup(bid: str):
        validate_id(bid)
        (manager.root / 'backups' / (bid + '.zip')).unlink(missing_ok=True)
        return {'deleted': bid}

    @app.post('/api/v1/backups')
    async def backup():
        from .backup import create_backup
        return await asyncio.to_thread(create_backup, manager)

    @app.get('/api/v1/backups/{bid}/download')
    def download_backup(bid: str):
        return FileResponse(backup_path(bid), filename='pokesim-' + bid + '.zip')

    def backup_path(bid):
        validate_id(bid)
        path = manager.root / 'backups' / (bid + '.zip')
        if not path.is_file():
            raise HTTPException(404, 'Backup not found')
        return path

    @app.get('/api/v1/backups/{bid}/inspect')
    def inspect_saved_backup(bid: str):
        from .backup import inspect_backup
        return inspect_backup(manager, backup_path(bid))

    @app.post('/api/v1/backups/upload')
    async def upload_backup(request: Request):
        from .backup import FREE_RESERVE, MAX_EXPANDED, inspect_backup, size_text
        manager.check_available()
        directory = manager.root / 'backups'
        directory.mkdir(exist_ok=True)
        bid = identifier()
        pending = directory / (bid + '.pending')
        try:
            total = 0
            with pending.open('xb') as output:
                async for chunk in request.stream():
                    total += len(chunk)
                    # The same bound create_backup keeps, so any backup this app wrote uploads.
                    if total > MAX_EXPANDED:
                        raise HTTPException(413, f'Backup upload exceeds {size_text(MAX_EXPANDED)}')
                    if shutil.disk_usage(directory).free - len(chunk) < FREE_RESERVE:
                        raise HTTPException(507, 'Not enough free disk space for this backup')
                    output.write(chunk)
            await after_body(request)
            result = await asyncio.to_thread(inspect_backup, manager, pending)
            os.utime(pending, (time.time(), result['created_at']))
            pending.replace(directory / (bid + '.zip'))
            return {'id': bid, **result}
        finally:
            pending.unlink(missing_ok=True)

    @app.post('/api/v1/backups/{bid}/load')
    async def load_saved_backup(bid: str, request: Request):
        from .backup import load_backup_adventure
        values = await json_body(request)
        return await asyncio.to_thread(load_backup_adventure, manager, backup_path(bid),
                                       values.get('adventure_id'), values.get('name'), values.get('request_id'),
                                       owner=owner_of(request))

    @app.post('/api/v1/imports')
    async def import_data(request: Request):
        from .migration import import_archive
        manager.check_available()
        imports = manager.root / 'imports'
        imports.mkdir(exist_ok=True)
        path = imports / (identifier() + '.zip')
        try:
            total = 0
            with path.open('xb') as output:
                async for chunk in request.stream():
                    total += len(chunk)
                    if total > 512 * 1024**2:
                        raise HTTPException(413, 'Import archive exceeds 512 MB')
                    output.write(chunk)
            await after_body(request)
            return await asyncio.to_thread(import_archive, manager, path, owner=owner_of(request))
        finally:
            path.unlink(missing_ok=True)
