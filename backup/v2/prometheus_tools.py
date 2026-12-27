"""Read-only, bounded Prometheus queries for the AIOps lab."""
import json
import os
import re
from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / '.env')
URL = os.getenv('PROMETHEUS_URL', 'http://127.0.0.1:9090').rstrip('/')


def query_prometheus(query):
    try:
        response = httpx.get(URL + '/api/v1/query', params={'query': query},
                             timeout=20, trust_env=False)
        response.raise_for_status()
        payload = response.json()
        if payload.get('status') != 'success':
            return {'status': 'error', 'query': query, 'error': payload.get('error')}
        rows = payload['data']['result']
        return {'status': 'success' if rows else 'no_data', 'query': query,
                'result': rows[:30], 'truncated': len(rows) > 30}
    except Exception as exc:
        return {'status': 'error', 'query': query, 'error': str(exc)}


def build_queries(namespace, workload):
    for value in (namespace, workload):
        if not re.fullmatch(r'[a-z0-9][a-z0-9.-]*', value):
            raise ValueError('Invalid Kubernetes resource name')
    ns = 'namespace="' + namespace + '"'
    dep = ns + ',deployment="' + workload + '"'
    containers = ns + ',container!="",container!="POD"'
    # Resolve Deployment -> ReplicaSet -> Pod ownership; do not use a name prefix.
    rs = 'kube_replicaset_owner{' + ns + ',owner_kind="Deployment",owner_name="' + workload + '"}'
    pods = 'kube_pod_owner{' + ns + ',owner_kind="ReplicaSet"}'
    owners = ('max by (namespace,pod) (label_replace(' + pods +
              ',"replicaset","$1","owner_name","(.*)") * on(namespace,replicaset) group_left '
              'max by(namespace,replicaset) (' + rs + '))')

    def scoped(expr):
        return '(' + expr + ') and on(namespace,pod) (' + owners + ')'

    svc = ('reporter="destination",destination_service_namespace="' + namespace +
           '",destination_service_name="' + workload + '"')
    return {
        'deployment_desired_replicas': 'max(kube_deployment_spec_replicas{' + dep + '})',
        'deployment_available_replicas': 'max(kube_deployment_status_replicas_available{' + dep + '})',
        'pod_readiness': scoped('kube_pod_status_ready{' + ns + ',condition="true"}'),
        'container_restarts_30m': scoped('sum by(namespace,pod,container)(increase(kube_pod_container_status_restarts_total{' + ns + '}[30m]))'),
        'cpu_usage_cores': scoped('sum by(namespace,pod)(rate(container_cpu_usage_seconds_total{' + containers + '}[5m]))'),
        'memory_usage_mib': scoped('sum by(namespace,pod)(container_memory_working_set_bytes{' + containers + '})/1024/1024'),
        'service_http_5xx_rate': 'sum(rate(istio_requests_total{' + svc + ',response_code=~"5.."}[5m]))',
        'service_p95_latency_ms': 'histogram_quantile(0.95,sum by(le)(rate(istio_request_duration_milliseconds_bucket{' + svc + '}[5m])))',
    }


def collect_metrics(namespace, workload):
    result = {}
    for name, query in build_queries(namespace, workload).items():
        print('[Prometheus] Collecting:', name, flush=True)
        result[name] = query_prometheus(query)
    return result


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--namespace', default=os.getenv('K8S_NAMESPACE', 'logistics-dev'))
    parser.add_argument('--name', default='order-service')
    args = parser.parse_args()
    print(json.dumps(collect_metrics(args.namespace, args.name), indent=2))
