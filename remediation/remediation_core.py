"""Local lab remediation. No arbitrary commands or model-controlled execution."""
import json, re, sqlite3, subprocess, uuid, datetime, shlex
from pathlib import Path
import sys, time
from contextlib import contextmanager
CONTEXT='kind-enterprise-k8s'
NS='logistics-dev'
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from aiops.observability import metrics as mon
DB=ROOT/'data'/'remediation.sqlite3'
BASE=['kubectl','--context',CONTEXT,'--namespace',NS,'--request-timeout=20s']

def now(): return datetime.datetime.now(datetime.timezone.utc).isoformat()
def run(args, timeout=30):
    return subprocess.run(BASE+args, capture_output=True,text=True,check=True,timeout=timeout).stdout

def name_ok(name):
    if not isinstance(name,str) or len(name)>63 or not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]*[a-z0-9])?',name): raise ValueError('Invalid deployment name')
    return name

def inventory():
    return sorted(x['metadata']['name'] for x in json.loads(run(['get','deployments','-o','json']))['items'])

def get(name): return json.loads(run(['get','deployment',name_ok(name),'-o','json']))

def prepare(name, action, replicas=None):
    name_ok(name)
    if action not in ('restart','scale'): raise ValueError('Action not allowed')
    if action=='scale' and (type(replicas) is not int or not 1<=replicas<=3): raise ValueError('Scale restricted to 1–3 replicas')
    d=get(name); m=d['metadata']; s=d['spec']
    if s.get('paused'): raise ValueError('Deployment is paused')
    if action=='scale':
        hpas=json.loads(run(['get','hpa','-o','json']))['items']
        if any(h['spec']['scaleTargetRef'].get('kind')=='Deployment' and h['spec']['scaleTargetRef'].get('name')==name for h in hpas): raise ValueError('HPA manages this deployment; scaling blocked')
        if s.get('replicas',1)==replicas: raise ValueError('Replica count already matches')
    else:
        if s.get('replicas',1)<1: raise ValueError('Deployment is scaled to zero')
        if s.get('strategy',{}).get('type','RollingUpdate')!='RollingUpdate': raise ValueError('Restart restricted to RollingUpdate deployments')
    patch=[{'op':'test','path':'/metadata/uid','value':m['uid']},{'op':'test','path':'/metadata/resourceVersion','value':m['resourceVersion']}]
    if action=='scale': patch.append({'op':'add','path':'/spec/replicas','value':replicas})
    else:
        annotations=s['template']['metadata'].get('annotations')
        if annotations is None: patch.append({'op':'add','path':'/spec/template/metadata/annotations','value':{'kubectl.kubernetes.io/restartedAt':now()}})
        else: patch.append({'op':'add','path':'/spec/template/metadata/annotations/kubectl.kubernetes.io~1restartedAt','value':now()})
    return {'id':uuid.uuid4().hex,'name':name,'action':action,'replicas':replicas,'before':s.get('replicas',1),'uid':m['uid'],'patch':patch,'created':now()}

def args(plan): return ['patch','deployment',name_ok(plan['name']),'--type=json','-p',json.dumps(plan['patch'],separators=(',',':'))]
def command(plan): return shlex.join(BASE+args(plan))
def dry_run(plan): return run(args(plan)+['--dry-run=server','-o','name'])

@contextmanager
def connect():
    DB.parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(DB,timeout=10)
    try:
        with c:
            c.execute('CREATE TABLE IF NOT EXISTS audit (id TEXT PRIMARY KEY, created TEXT, target TEXT, action TEXT, reason TEXT, command TEXT, status TEXT, detail TEXT, updated TEXT)')
            yield c
    finally:
        c.close()

def history():
    with connect() as c:
        c.row_factory=sqlite3.Row
        return [dict(r) for r in c.execute('SELECT * FROM audit ORDER BY created DESC LIMIT 100')]

def update(id,status,detail):
    with connect() as c: c.execute('UPDATE audit SET status=?,detail=?,updated=? WHERE id=?',(status,detail[:2000],now(),id))

def execute(plan, approval, reason):
    if approval != 'APPROVE '+plan['name'] or not reason.strip(): raise ValueError('Explicit approval and reason required')
    age=(datetime.datetime.now(datetime.timezone.utc)-datetime.datetime.fromisoformat(plan['created'])).total_seconds()
    if not 0<=age<=300: raise ValueError('Plan expired; create a new preview')
    # Recheck policy, including HPA, but do not replace the reviewed patch.
    fresh=prepare(plan['name'],plan['action'],plan['replicas'])
    if fresh['patch'][:2]!=plan['patch'][:2]: raise ValueError('Deployment changed; create a new preview')
    dry_run(plan)
    with connect() as c:
        c.execute('INSERT INTO audit VALUES (?,?,?,?,?,?,?,?,?)',(plan['id'],plan['created'],plan['name'],plan['action'],reason[:1000],command(plan),'executing','Approved locally',now()))
    started=time.monotonic()
    try:
        run(args(plan)+['-o','name'])
    except Exception as e:
        update(plan['id'],'outcome_unknown',str(e)); mon.record(plan['action'],'outcome_unknown',time.monotonic()-started); return 'outcome_unknown'
    update(plan['id'],'applied','API accepted patch; checking rollout')
    try:
        run(['rollout','status','deployment/'+plan['name'],'--timeout=90s'],timeout=110)
        d=get(plan['name']); s=d['spec']; t=d.get('status',{}); n=s.get('replicas',1)
        if d['metadata']['uid']!=plan['uid'] or (plan['action']=='scale' and n!=plan['replicas']) or t.get('observedGeneration',0)<d['metadata']['generation'] or t.get('availableReplicas',0)<n or t.get('updatedReplicas',0)<n: raise ValueError('Deployment state did not match expected readiness')
        update(plan['id'],'rollout_ready','Deployment rollout ready; application health still requires verification'); mon.record(plan['action'],'rollout_ready',time.monotonic()-started); return 'rollout_ready'
    except Exception as e:
        update(plan['id'],'applied_unverified',str(e)); mon.record(plan['action'],'applied_unverified',time.monotonic()-started); return 'applied_unverified'
