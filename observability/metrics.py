"""Cross-process metrics, stored as bounded aggregate rows in a separate SQLite DB."""
import math
import sqlite3
import time
from pathlib import Path
from prometheus_client import Counter, Gauge, Histogram, REGISTRY, start_http_server
from prometheus_client.core import CounterMetricFamily, HistogramMetricFamily, GaugeMetricFamily

DB = Path(__file__).resolve().parents[1] / 'data' / 'observability.sqlite3'
BUCKETS = (1, 5, 10, 30, 60, 120, 300, 600, 1200, 1800)
ALLOWED = {'agent': {'success','failed'}, 'chatbot': {'success','failed','incomplete'}, 'restart': {'rollout_ready','applied_unverified','outcome_unknown'}, 'scale': {'rollout_ready','applied_unverified','outcome_unknown'}}

def connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=3)
    c.execute('CREATE TABLE IF NOT EXISTS aggregates (kind TEXT, source TEXT, status TEXT, bucket TEXT, value REAL NOT NULL, PRIMARY KEY(kind,source,status,bucket))')
    return c

def record(source, status, seconds, inference=None):
    """Never alter application success/failure because metrics persistence failed."""
    try:
        if source not in ALLOWED or status not in ALLOWED[source]: return
        if not math.isfinite(seconds) or seconds < 0: return
        rows = [('count',source,status,'',1),('sum',source,status,'',seconds)]
        rows += [('bucket',source,status,str(b),1) for b in BUCKETS if seconds <= b]
        if inference and source in ('agent','chatbot'):
            if isinstance(inference.get('total_duration'), (int, float)) and math.isfinite(inference['total_duration']) and inference['total_duration'] >= 0:
                rows.append(('ollama',source,'responses','',1))
            for key in ('prompt_eval_count','eval_count','eval_duration','total_duration'):
                v = inference.get(key)
                if isinstance(v,(int,float)) and math.isfinite(v) and v >= 0:
                    rows.append(('ollama',source,key,'',v / 1e9 if key.endswith('duration') else v))
        c = connect()
        try:
            with c:
                c.executemany('INSERT INTO aggregates VALUES (?,?,?,?,?) ON CONFLICT(kind,source,status,bucket) DO UPDATE SET value=value+excluded.value', rows)
        finally: c.close()
    except Exception as e:
        print('[metrics] persistence failed:',type(e).__name__,flush=True)

class DurableCollector:
    def collect(self):
        health=GaugeMetricFamily('aiops_metrics_storage_up','SQLite metrics store readable')
        try:
            c=connect()
            try: rows=dict(((k,s,t,b),v) for k,s,t,b,v in c.execute('SELECT * FROM aggregates'))
            finally: c.close()
        except Exception:
            health.add_metric([],0); yield health; return
        health.add_metric([],1); yield health
        count=CounterMetricFamily('aiops_operations_total','Completed operations by source and outcome',labels=['source','status'])
        hist=HistogramMetricFamily('aiops_operation_duration_seconds','Operation duration',labels=['source','status'])
        for source, statuses in ALLOWED.items():
            for status in sorted(statuses):
                n=rows.get(('count',source,status,''),0)
                count.add_metric([source,status],n)
                buckets=[(str(b),rows.get(('bucket',source,status,str(b)),0)) for b in BUCKETS]+[('+Inf',n)]
                hist.add_metric([source,status],buckets,rows.get(('sum',source,status,''),0))
        yield count; yield hist
        for key,metric in [('responses','aiops_ollama_responses'),('prompt_eval_count','aiops_ollama_prompt_tokens'),('eval_count','aiops_ollama_output_tokens'),('eval_duration','aiops_ollama_eval_seconds'),('total_duration','aiops_ollama_total_seconds')]:
            m=CounterMetricFamily(metric,'Accumulated Ollama response metadata',labels=['source'])
            for s in ('agent','chatbot'): m.add_metric([s],rows.get(('ollama',s,key,''),0))
            yield m

# Only webhook exposes these process-local series. No names, tokens or alert text in labels.
REQUESTS=Counter('aiops_webhook_requests_total','Webhook POST responses',['status'])
ACCEPTED=Counter('aiops_alerts_accepted_total','Accepted alerts')
SKIPPED=Counter('aiops_alerts_skipped_total','Skipped alerts')
ACTIVE=Gauge('aiops_active_investigations','Active webhook investigations')
WORKER=Counter('aiops_worker_investigations_total','Webhook worker attempts',['status'])
WORKER_TIME=Histogram('aiops_worker_duration_seconds','Webhook worker runtime',buckets=BUCKETS)
DEPTH=Gauge('aiops_investigation_queue_depth','Waiting jobs')

def start(queue):
    DEPTH.set_function(queue.qsize)
    for status in ('202','400','401','404','413','503'): REQUESTS.labels(status)
    for status in ('success','failed'): WORKER.labels(status)
    REGISTRY.register(DurableCollector())
    start_http_server(9105,addr='0.0.0.0')
