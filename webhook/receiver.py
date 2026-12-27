"""Local lab Alertmanager receiver. No Kubernetes writes."""
import hashlib
import hmac
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from aiops.observability import metrics as mon

NAMESPACE = os.environ.get('K8S_NAMESPACE', 'logistics-dev')
TOKEN = os.environ.get('AIOPS_WEBHOOK_TOKEN', '')
JOBS = queue.Queue(maxsize=10)
LOCK = threading.Lock()
SEEN = {}
MAX_BODY = 256 * 1024
NAME = re.compile(r'[a-z0-9][a-z0-9.-]{0,252}')


def job_for(alert):
    if not isinstance(alert, dict) or alert.get('status') != 'firing':
        return None
    labels = alert.get('labels', {})
    if not isinstance(labels, dict) or labels.get('namespace') != NAMESPACE or labels.get('aiops') != 'enabled':
        return None
    name = labels.get('deployment') or labels.get('pod') or ''
    kind = 'deployment' if labels.get('deployment') else 'pod'
    if not isinstance(name, str) or (name and not NAME.fullmatch(name)):
        return None
    alertname = str(labels.get('alertname', 'UnknownAlert'))[:100]
    start = str(alert.get('startsAt', ''))[:100]
    fingerprint = hashlib.sha256(json.dumps([labels, start], sort_keys=True).encode()).hexdigest()
    question = f'Investigate firing alert {alertname}. Verify current status, distinguish historical evidence, and recommend fixes for human review only.'
    args = [sys.executable, '-u', str(ROOT / 'agent/incident-agent.py'), question, '--namespace', NAMESPACE]
    if name:
        args += ['--kind', kind, '--name', name]
    return fingerprint, args


def worker():
    while True:
        key, args = JOBS.get()
        started = time.monotonic()
        mon.ACTIVE.inc()
        try:
            print('[worker] Investigation started', key[:12], flush=True)
            result = subprocess.run(args, cwd=ROOT.parent, timeout=1200, check=False)
            if result.returncode:
                raise RuntimeError(f'Agent exit code {result.returncode}')
            mon.WORKER.labels('success').inc()
            print('[worker] Investigation completed', key[:12], flush=True)
        except Exception as exc:
            mon.WORKER.labels('failed').inc()
            print('[worker] Failed:', type(exc).__name__, str(exc)[:200], flush=True)
            with LOCK:
                SEEN.pop(key, None)
        finally:
            mon.ACTIVE.dec()
            mon.WORKER_TIME.observe(time.monotonic()-started)
            JOBS.task_done()


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, data):
        if self.command == 'POST' and self.path == '/webhook':
            mon.REQUESTS.labels(str(status)).inc()
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == '/health':
            self.reply(200, {'status': 'ok'})
        else:
            self.reply(404, {'error': 'not found'})

    def do_POST(self):
        if self.path != '/webhook':
            return self.reply(404, {'error': 'not found'})
        if not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + TOKEN):
            return self.reply(401, {'error': 'unauthorized'})
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= MAX_BODY:
                return self.reply(413, {'error': 'invalid body size'})
            self.connection.settimeout(10)
            payload = json.loads(self.rfile.read(size))
            alerts = payload['alerts']
            if not isinstance(alerts, list) or len(alerts) > 100:
                raise ValueError('invalid alerts')
        except (ValueError, KeyError, TypeError, OSError):
            return self.reply(400, {'error': 'invalid payload'})
        accepted = skipped = 0
        with LOCK:
            now = time.monotonic()
            for key in list(SEEN):
                if now - SEEN[key] > 86400:
                    del SEEN[key]
            for alert in alerts:
                job = job_for(alert)
                if job is None or job[0] in SEEN:
                    skipped += 1
                    mon.SKIPPED.inc()
                    continue
                if JOBS.full() or len(SEEN) >= 10000:
                    return self.reply(503, {'accepted': accepted, 'error': 'capacity reached; retry'})
                SEEN[job[0]] = now
                JOBS.put_nowait(job)
                accepted += 1
                mon.ACCEPTED.inc()
        self.reply(202, {'accepted': accepted, 'skipped': skipped})


if __name__ == '__main__':
    if len(TOKEN) < 32:
        sys.exit('Set AIOPS_WEBHOOK_TOKEN (minimum 32 characters)')
    mon.start(JOBS)
    threading.Thread(target=worker, daemon=True).start()
    address = os.environ.get('AIOPS_BIND', '127.0.0.1')
    print(f'Listening on {address}:8089', flush=True)
    ThreadingHTTPServer((address, 8089), Handler).serve_forever()
