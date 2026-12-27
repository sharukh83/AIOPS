import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import tarfile

DBS = ('incidents.sqlite3', 'remediation.sqlite3', 'observability.sqlite3')

def digest(path):
    with path.open('rb') as f:
        sha256 = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            sha256.update(chunk)
        return sha256.hexdigest()

def verify_db(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise RuntimeError(f'Integrity check failed: {path.name}')

def backup(data, reports, output, retention=7):
    os.umask(0o077)
    output.mkdir(parents=True, exist_ok=True)
    name = 'aiops-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    with tempfile.TemporaryDirectory(prefix='.staging-', dir=output) as temp:
        stage = Path(temp)
        (stage/'data').mkdir()
        (stage/'reports').mkdir()
        missing = []
        for filename in DBS:
            src = data/filename
            if not src.is_file():
                missing.append(filename)
                continue
            if src.is_symlink():
                raise RuntimeError('Unexpected database symlink')
            dst = stage/'data'/filename
            with closing(sqlite3.connect(src.resolve().as_uri()+'?mode=ro', uri=True, timeout=15)) as source, closing(sqlite3.connect(dst)) as target:
                source.backup(target, pages=128, sleep=0.2)
                target.execute('PRAGMA journal_mode=DELETE')
            verify_db(dst)
        if not (stage/'data'/'incidents.sqlite3').is_file():
            raise RuntimeError('Required incidents.sqlite3 is missing; initialize incident management first')
        for src in sorted(reports.rglob('*')):
            if src.is_symlink() or not src.is_file() or not src.name.endswith(('.md','.evidence.txt')):
                continue
            dst = stage/'reports'/src.relative_to(reports)
            dst.parent.mkdir(parents=True, exist_ok=True)
            before = src.stat()
            shutil.copyfile(src,dst)
            after = src.stat()
            if (before.st_size,before.st_mtime_ns,before.st_ino) != (after.st_size,after.st_mtime_ns,after.st_ino):
                raise RuntimeError(f'Report changed during backup: {src.name}; retry when idle')
        files = {p.relative_to(stage).as_posix(): digest(p) for p in stage.rglob('*') if p.is_file()}
        (stage/'manifest.json').write_text(json.dumps({'created_utc':datetime.now(timezone.utc).isoformat(),'missing_databases':missing,'sha256':files},indent=2))
        archive = output/(name+'.tar.gz')
        partial = output/('.'+name+'.partial')
        try:
            with tarfile.open(partial,'w:gz') as tar:
                for p in sorted(stage.rglob('*')):
                    if p.is_file(): tar.add(p,arcname=p.relative_to(stage).as_posix(),recursive=False)
            os.replace(partial,archive)
        finally:
            partial.unlink(missing_ok=True)
    cutoff=time.time()-retention*86400
    for p in output.glob('aiops-*.tar.gz'):
        if p.is_file() and not p.is_symlink() and p.stat().st_mtime<cutoff:
            p.unlink()
    print(f'Backup complete: {archive}; files={len(files)}; missing optional databases={missing}',flush=True)
    return archive

def restore(archive, destination):
    os.umask(0o077)
    if destination.exists(): raise RuntimeError('Restore destination must not exist')
    destination.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        stage=Path(temp)/'restore'; stage.mkdir()
        with tarfile.open(archive,'r:gz') as tar:
            seen=set()
            for member in tar:
                p=Path(member.name)
                if not member.isfile() or p.is_absolute() or '..' in p.parts or member.name in seen or not (member.name=='manifest.json' or (len(p.parts)>1 and p.parts[0] in ('data','reports'))):
                    raise RuntimeError('Unsafe archive member')
                seen.add(member.name)
                target=stage/p; target.parent.mkdir(parents=True,exist_ok=True)
                with tar.extractfile(member) as source, target.open('xb') as dest: shutil.copyfileobj(source,dest)
        manifest=json.loads((stage/'manifest.json').read_text())
        actual={p.relative_to(stage).as_posix():digest(p) for p in stage.rglob('*') if p.is_file() and p.name!='manifest.json'}
        if actual!=manifest['sha256']: raise RuntimeError('Checksum verification failed')
        for p in (stage/'data').glob('*.sqlite3'): verify_db(p)
        (stage/'reports').mkdir(exist_ok=True)
        stage.rename(destination)
    print(f'Restore verified: {destination}',flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser(); subs=parser.add_subparsers(dest='command',required=True)
    b=subs.add_parser('backup'); b.add_argument('--data',type=Path,default=Path('/source/data')); b.add_argument('--reports',type=Path,default=Path('/source/reports')); b.add_argument('--output',type=Path,default=Path('/backups')); b.add_argument('--retention',type=int,default=7)
    r=subs.add_parser('restore'); r.add_argument('archive',type=Path); r.add_argument('destination',type=Path)
    args=parser.parse_args()
    if args.command=='backup': backup(args.data,args.reports,args.output,args.retention)
    else: restore(args.archive,args.destination)
