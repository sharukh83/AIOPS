"""Bounded read-only Loki log collection for the local AIOps lab."""
import argparse
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / '.env')
URL = os.getenv('LOKI_URL', 'http://127.0.0.1:3100').rstrip('/')
NAMESPACE = os.getenv('K8S_NAMESPACE', 'logistics-dev')
PATTERN = '(?i)error|exception|fatal|panic|failed|timeout|connection refused|outofmemory|oomkilled'


def redact(text):
    text = re.sub(r'(?i)(password|passwd|token|api[_-]?key|secret)(["\']?\s*[:=]\s*["\']?)([^"\s\',}]+)', r'\1\2[REDACTED]', text)
    text = re.sub(r'(?i)Bearer\s+[A-Za-z0-9._~+/-]+=*', 'Bearer [REDACTED]', text)
    return re.sub(r'://[^/\s:@]+:[^@\s/]+@', '://[REDACTED]@', text)


def collect_logs(namespace, name='', kind='deployment', minutes=30):
    if namespace != NAMESPACE or any(not re.fullmatch(r'[a-z0-9][a-z0-9.-]*', v) for v in [namespace] + ([name] if name else [])):
        raise ValueError('Invalid resource or disallowed namespace')
    if not 1 <= minutes <= 120:
        raise ValueError('Time window must be 1-120 minutes')
    if name and kind not in ('pod', 'deployment'):
        return {'status': 'unsupported', 'note': 'Loki supports pod, deployment or namespace scope only'}
    selector = 'namespace=' + json.dumps(namespace)
    if name:
        selector += ',' + ('pod' if kind == 'pod' else 'app') + '=' + json.dumps(name)
    selector = '{' + selector + '}'
    end = time.time_ns()
    start = end - minutes * 60 * 10**9
    def query(expression, limit):
        try:
            r = httpx.get(URL + '/loki/api/v1/query_range', params={'query': expression, 'start': str(start), 'end': str(end), 'limit': limit, 'direction': 'backward'}, timeout=20, trust_env=False)
            r.raise_for_status()
            payload = r.json()
            if payload.get('status') != 'success' or payload.get('data', {}).get('resultType') != 'streams':
                raise ValueError('Unexpected Loki response')
            rows = []
            for stream in payload['data']['result']:
                labels = stream.get('stream', {})
                for ts, message in stream.get('values', []):
                    rows.append((int(ts), labels, message))
            rows.sort(key=lambda row: row[0], reverse=True)
            return {'status': 'success' if rows else 'no_data', 'sample_count': min(len(rows), limit), 'possibly_truncated': len(rows) >= limit, 'logs': [{'timestamp': datetime.fromtimestamp(ts / 10**9, timezone.utc).isoformat(), 'pod': labels.get('pod', ''), 'container': labels.get('container', ''), 'message': redact(message)[:400]} for ts, labels, message in rows[:limit]]}
        except Exception as exc:
            return {'status': 'error', 'error': redact(str(exc))}
    print('[Loki] Collecting error logs', flush=True)
    errors = query(selector + ' |~ ' + json.dumps(PATTERN), 8)
    print('[Loki] Collecting recent logs', flush=True)
    recent = query(selector, 4)
    return {'selector': selector, 'window_minutes': minutes, 'end_utc': datetime.fromtimestamp(end / 10**9, timezone.utc).isoformat(), 'note': 'Historical samples, not proof of current failure. Deployment app label is a proxy for ownership, not verified ownership. No data is not proof of health.', 'error_logs': errors, 'recent_logs': recent}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--namespace', default=NAMESPACE)
    p.add_argument('--kind', choices=['pod', 'deployment'], default='deployment')
    p.add_argument('--name', default='')
    p.add_argument('--minutes', type=int, default=30)
    a = p.parse_args()
    print(json.dumps(collect_logs(a.namespace, a.name, a.kind, a.minutes), indent=2))
