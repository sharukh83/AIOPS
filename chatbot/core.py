"""Deterministic read-only routing for the local AIOps chatbot."""
import json
import re

NAME = re.compile(r'[a-z0-9][a-z0-9.-]*\Z')


def plan(question, inventory, previous=None):
    q = question.lower()
    if re.search(r'\b(delete|restart|scale|rollback|patch|apply|drain|cordon|exec)\b', q) and re.search(r'\b(do it|execute|run|please|now|automatically)\b', q):
        return {'mode': 'blocked'}
    matches = [(k, n) for k, n in inventory if NAME.fullmatch(n) and re.search(r'(?<![\w.-])'+re.escape(n)+r'(?![\w.-])', q)]
    if len(matches) > 1 and len({n for _, n in matches}) == 1:
        preferred = 'service' if re.search(r'\bservice\s+'+re.escape(matches[0][1])+r'\b', q) else 'deployment'
        matches = [m for m in matches if m[0] == preferred] or matches
    if len(matches) > 1:
        return {'mode': 'clarify', 'targets': matches}
    target = matches[0] if matches else None
    # Explicit unknown names must not silently become namespace-wide diagnoses.
    explicit = re.search(r'\b(pod|deployment|statefulset|daemonset|service)\s+([a-z0-9][a-z0-9.-]*)', q)
    if not target and explicit and '-' in explicit.group(2):
        return {'mode': 'unknown', 'target': explicit.group(2)}
    if not target and previous and re.search(r'\b(it|its|that pod|that service|same workload|this workload)\b', q):
        if tuple(previous) in inventory:
            target = tuple(previous)
        else:
            return {'mode': 'unknown', 'target': previous[1]}
    if re.search(r'\b(upgrade|version skew)\b', q) and not target:
        version = re.search(r'\b1\.\d{1,2}\b', q)
        return {'mode': 'upgrade', 'version': version.group() if version else None}
    if target:
        return {'mode': 'target', 'kind': target[0], 'name': target[1]}
    if re.search(r'\b(security|audit|compliance|hardening)\b', q):
        return {'mode': 'audit'}
    if re.search(r'\b(cpu|memory|oom|resource usage|top|consum\w*)\b', q):
        return {'mode': 'top', 'sort': 'memory' if re.search(r'\b(memory|oom)\b', q) else 'cpu'}
    if re.search(r'\b(kafka|lag)\b', q):
        return {'mode': 'kafka'}
    return {'mode': 'overview'}


def tool_plan(route, ns):
    mode = route['mode']
    if mode == 'upgrade':
        return [('get_cluster_upgrade_readiness', {'target': route['version']} if route.get('version') else {})]
    if mode == 'audit':
        return [('get_cluster_audit', {'namespace': ns, 'category': 'Security', 'limit': 10})]
    if mode == 'top':
        return [('top_resources', {'namespace': ns, 'kind': 'workloads', 'sort': route['sort'], 'limit': 8})]
    if mode == 'kafka':
        return [('discover_metrics', {'match': '{__name__="kafka_consumergroup_lag",namespace="messaging"}', 'limit': 10}), ('query_prometheus', {'query': 'topk(5, kafka_consumergroup_lag{namespace="messaging"})', 'type': 'instant'})]
    if mode == 'overview':
        return [('get_cluster_overview', {'namespace': ns}), ('issues', {'namespace': ns, 'limit': 10})]
    return []


def unpack(data):
    content = data.get('structuredContent')
    if content is None:
        content = data.get('content', [])
        if len(content) == 1 and content[0].get('type') == 'text':
            raw = content[0].get('text', '')
            try:
                content = json.loads(raw)
            except ValueError:
                content = raw
    return {'status': 'error' if data.get('isError') or (isinstance(content, dict) and content.get('error')) else 'success', 'data': content}


def bounded(items, redact, limit=14000):
    if not items:
        return 'No evidence collected.'
    parts = []
    for key, value in items.items():
        text = redact(json.dumps(value, ensure_ascii=False))
        cap = limit // len(items)
        parts.append(f'{key}: '+text[:cap]+ (' [TRUNCATED; incomplete evidence]' if len(text)>cap else ''))
    return '\n\n'.join(parts)
