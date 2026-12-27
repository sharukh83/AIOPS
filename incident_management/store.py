"""Local SQLite investigation register; no Kubernetes writes."""
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'data' / 'incidents.sqlite3'
REPORTS = ROOT / 'reports'
STATUSES = ('Needs review', 'Open', 'Investigating', 'Resolved', 'Not an incident')
SEVERITIES = ('Unclassified', 'Critical', 'High', 'Medium', 'Low')
PATTERN = re.compile(r'incident-(\d{8}-\d{6})(?:-(\d{6}))?\.md')


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def parse_time(value):
    if not value or not value.strip():
        return None
    dt = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
    if dt.tzinfo is None:
        raise ValueError('Timestamp must include a timezone, e.g. +00:00')
    return dt.astimezone(timezone.utc).isoformat(timespec='seconds')


def connect(path=DB):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.exists():
        fd = os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute('''CREATE TABLE IF NOT EXISTS incidents (
        id INTEGER PRIMARY KEY, report_name TEXT NOT NULL UNIQUE,
        report_generated_at TEXT NOT NULL, imported_at TEXT NOT NULL,
        namespace TEXT NOT NULL, question TEXT NOT NULL,
        resource TEXT NOT NULL DEFAULT '', severity TEXT NOT NULL DEFAULT 'Unclassified',
        status TEXT NOT NULL DEFAULT 'Needs review', onset_at TEXT, detected_at TEXT,
        resolved_at TEXT, notes TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL)''')
    conn.commit()
    return conn


def import_reports(conn, folder=REPORTS):
    added = 0
    for path in sorted(Path(folder).glob('incident-*.md')):
        match = PATTERN.fullmatch(path.name)
        if not match or path.is_symlink() or not path.is_file() or path.stat().st_size > 2_000_000:
            continue
        try:
            dt = datetime.strptime(match[1], '%Y%m%d-%H%M%S').replace(tzinfo=timezone.utc)
            body = path.read_text(encoding='utf-8', errors='replace')
        except (ValueError, OSError):
            continue
        def field(key):
            m = re.search(r'^' + key + r':\s*([^\n]+)', body, re.M)
            return m[1].strip()[:2000] if m else ''
        stamp = now()
        cur = conn.execute('''INSERT OR IGNORE INTO incidents
            (report_name,report_generated_at,imported_at,namespace,question,updated_at)
            VALUES (?,?,?,?,?,?)''', (path.name, dt.isoformat(), stamp, field('Namespace'), field('Question'), stamp))
        added += cur.rowcount
    conn.commit()
    return added


def rows(conn):
    return [dict(r) for r in conn.execute('SELECT * FROM incidents ORDER BY report_generated_at DESC,id DESC')]


def update(conn, ident, status, severity, resource, onset, detected, resolved, notes):
    if status not in STATUSES or severity not in SEVERITIES:
        raise ValueError('Invalid status or severity')
    onset, detected, resolved = map(parse_time, (onset, detected, resolved))
    if status == 'Resolved' and not resolved:
        raise ValueError('Enter the verified resolution timestamp')
    if status != 'Resolved' and resolved:
        raise ValueError('Clear resolution timestamp for non-resolved records')
    times = [t for t in (onset, detected, resolved) if t]
    if times != sorted(times) or any(t > now() for t in times):
        raise ValueError('Timestamps must be chronological and not in the future')
    conn.execute('''UPDATE incidents SET status=?,severity=?,resource=?,onset_at=?,detected_at=?,resolved_at=?,notes=?,updated_at=? WHERE id=?''',
        (status,severity,resource[:300],onset,detected,resolved,notes[:10000],now(),ident))
    conn.commit()


def metrics(records):
    confirmed = [r for r in records if r['status'] in ('Open','Investigating','Resolved')]
    def elapsed(a,b,r):
        return (datetime.fromisoformat(r[b])-datetime.fromisoformat(r[a])).total_seconds()/60
    detect = [elapsed('onset_at','detected_at',r) for r in confirmed if r['onset_at'] and r['detected_at']]
    resolve = [elapsed('detected_at','resolved_at',r) for r in confirmed if r['status']=='Resolved' and r['detected_at'] and r['resolved_at']]
    return {'active':sum(r['status'] in ('Open','Investigating') for r in confirmed), 'review':sum(r['status']=='Needs review' for r in records), 'resolved':sum(r['status']=='Resolved' for r in confirmed), 'mttd':sum(detect)/len(detect) if detect else None,'mttd_n':len(detect),'mttr':sum(resolve)/len(resolve) if resolve else None,'mttr_n':len(resolve)}


def read_report(name, evidence=False, folder=REPORTS):
    if not PATTERN.fullmatch(name):
        raise ValueError('Invalid report name')
    p = Path(folder)/name
    if evidence:
        p = p.with_suffix('.evidence.txt')
    if p.is_symlink() or not p.is_file() or p.stat().st_size > 2_000_000:
        return None
    return p.read_text(encoding='utf-8', errors='replace')


if __name__ == '__main__':
    with closing(connect()) as conn:
        print('Imported:', import_reports(conn))
        print('Records:', len(rows(conn)))
        print('Database:', DB)
