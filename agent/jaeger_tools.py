"""Bounded Jaeger v3 HTTP trace sampling for the local lab."""
import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / '.env')
URL = os.getenv('JAEGER_URL', 'http://127.0.0.1:16686').rstrip('/')
NS = os.getenv('K8S_NAMESPACE', 'logistics-dev')

def list_services():
    r = httpx.get(URL + '/api/v3/services', timeout=15, trust_env=False)
    r.raise_for_status()
    services = r.json()['services']
    if not isinstance(services, list) or not all(isinstance(s, str) for s in services):
        raise ValueError('Unexpected service list')
    return services

def attrs(obj):
    return {a['key']: next(iter(a.get('value', {}).values()), None) for a in obj.get('attributes', []) if 'key' in a}

def summarize(frames, namespace):
    spans = {}
    seen = False
    for frame in frames:
        if frame.get('error'):
            raise ValueError('Jaeger returned a stream error')
        data = frame.get('result', frame)
        if 'resourceSpans' not in data:
            raise ValueError('Unexpected Jaeger trace response')
        seen = True
        for rs in data['resourceSpans']:
            ra = attrs(rs.get('resource', {}))
            for scope in rs.get('scopeSpans', []):
                for s in scope.get('spans', []):
                    a = attrs(s)
                    ns = ra.get('k8s.namespace.name') or a.get('k8s.namespace.name')
                    if ns and ns != namespace:
                        continue
                    tid, sid = s.get('traceId'), s.get('spanId')
                    if not tid or not sid:
                        continue
                    try:
                        duration = (int(s['endTimeUnixNano']) - int(s['startTimeUnixNano'])) / 1e6
                        if duration < 0:
                            duration = None
                    except (KeyError, ValueError, TypeError):
                        duration = None
                    code = a.get('http.response.status_code', a.get('http.status_code'))
                    status = s.get('status', {}).get('code')
                    error = status in (2, 'STATUS_CODE_ERROR') or str(code).startswith('5') and len(str(code)) == 3
                    spans[(tid, sid)] = {'trace_id': tid, 'span_id': sid, 'parent_span_id': s.get('parentSpanId'), 'service': str(ra.get('service.name', 'unknown'))[:120], 'operation': str(s.get('name', ''))[:120], 'namespace_verified': ns == namespace, 'duration_ms': duration, 'http_status': code, 'error_signal': bool(error)}
    rows = list(spans.values())
    rows.sort(key=lambda s: (s['error_signal'], s['duration_ms'] if s['duration_ms'] is not None else -1), reverse=True)
    return {'status': 'success' if rows else 'no_data', 'sampled_traces': len({s['trace_id'] for s in rows}), 'sampled_spans': len(rows), 'error_spans': sum(s['error_signal'] for s in rows), 'selected_spans': rows[:6], 'selection_truncated': len(rows)>6, 'note': 'Bounded historical trace sample, not a population error rate or proof of causality. Namespace is unverified when missing in telemetry. Slow parent spans may include child duration.'}

def collect_traces(namespace, name='', kind='deployment', minutes=30, service=None):
    if namespace != NS or not 1 <= minutes <= 120:
        raise ValueError('Invalid namespace or time window')
    if not service and (not name or kind not in ('deployment', 'service')):
        return {'status':'unsupported', 'note':'Select deployment/service or explicit Jaeger service; pod and namespace-wide trace attribution is not inferred.'}
    print('[Jaeger] Discovering services', flush=True)
    try:
        services = list_services()
        candidates = [service] if service else [name + '.' + namespace, name + '.' + namespace + '.svc.cluster.local', name]
        chosen = next((s for s in candidates if s in services), None)
        if not chosen:
            return {'status':'no_data', 'note':'No exact service match; use --service with a discovered name.', 'available_services':services[:30]}
        end = datetime.now(timezone.utc)
        start = end - timedelta(minutes=minutes)
        print('[Jaeger] Collecting trace sample', flush=True)
        params = {'query.serviceName':chosen, 'query.startTimeMin':start.isoformat(), 'query.startTimeMax':end.isoformat(), 'query.searchDepth':5}
        frames = []
        size = 0
        capped = False
        with httpx.stream('GET', URL+'/api/v3/traces', params=params, timeout=25, trust_env=False) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line.strip():
                    continue
                size += len(line)
                if size > 2_000_000 or len(frames)>=20:
                    capped = True
                    break
                frames.append(json.loads(line))
        result = summarize(frames, namespace)
        if capped and not frames:
            result['status'] = 'partial'
        result.update(service=chosen, window_minutes=minutes, end_utc=end.isoformat(), response_capped=capped)
        return result
    except Exception as exc:
        return {'status':'error', 'error':str(exc)[:300]}

if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--namespace', default=NS)
    p.add_argument('--name', default='')
    p.add_argument('--kind', default='deployment')
    p.add_argument('--service')
    p.add_argument('--minutes', type=int, default=30)
    p.add_argument('--list-services', action='store_true')
    a=p.parse_args()
    print(json.dumps(list_services() if a.list_services else collect_traces(a.namespace,a.name,a.kind,a.minutes,a.service),indent=2))
