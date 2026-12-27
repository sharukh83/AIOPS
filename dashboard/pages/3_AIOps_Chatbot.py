"""Local read-only AIOps chat page. Requires existing Agent v4."""
import asyncio
import time
import importlib.util
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import urlparse

import httpx
import streamlit as st
from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT.parent))
from aiops.observability import metrics as mon
load_dotenv(ROOT / '.env')
NS = os.getenv('K8S_NAMESPACE', 'logistics-dev')
CONTEXT = 'kind-enterprise-k8s'
sys.path.insert(0, str(ROOT / 'chatbot'))
sys.path.insert(0, str(ROOT / 'agent'))
from core import plan, tool_plan, unpack, bounded

st.set_page_config(page_title='AIOps Chatbot', page_icon='🤖', layout='wide')
st.title('AIOps Kubernetes Chatbot')
st.caption(f'Local Ollama • {NS} • Read-only • KIND')

spec = importlib.util.spec_from_file_location('aiops_existing_agent', ROOT/'agent'/'incident-agent.py')
agent = importlib.util.module_from_spec(spec)
try:
    spec.loader.exec_module(agent)
except Exception as exc:
    st.error(f'Cannot load existing Agent v4: {exc}')
    st.stop()


def inventory():
    p = subprocess.run(['kubectl','--context',CONTEXT,'-n',NS,'get','deployments,pods,statefulsets,daemonsets,services','-o','json','--request-timeout=15s'], capture_output=True,text=True,check=True,timeout=25)
    return [(x['kind'].lower(),x['metadata']['name']) for x in json.loads(p.stdout)['items']]


async def radar(route):
    if urlparse(agent.RADAR_URL).path.rstrip('/') != '/mcp-readonly':
        raise ValueError('Read-only MCP endpoint required')
    result = {}
    async with streamablehttp_client(agent.RADAR_URL) as (reader, writer, _):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            catalog = await session.list_tools()
            available = {t.name for t in catalog.tools}
            for i,(tool,args) in enumerate(tool_plan(route,NS),1):
                item = {'source':tool, 'arguments':args}
                try:
                    if tool not in available:
                        raise ValueError('Tool unavailable')
                    response = await asyncio.wait_for(session.call_tool(tool,arguments=args),timeout=90)
                    item.update(unpack(response.model_dump(mode='json',exclude_none=True)))
                except Exception as exc:
                    item.update(status='error',error=str(exc))
                result[f'E{i}'] = item
    return result


def collect(route, progress):
    if route['mode'] != 'target':
        progress.write('Reading Radar MCP evidence...')
        return asyncio.run(asyncio.wait_for(radar(route),timeout=180))
    kind,name = route['kind'],route['name']
    progress.write(f'Radar diagnostics: {kind}/{name}')
    e = asyncio.run(asyncio.wait_for(agent.collect_evidence(NS,kind,name),timeout=240))
    if kind == 'deployment':
        progress.write('Prometheus metrics...')
        metrics = agent.collect_metrics(NS,name)
        e['E5'] = {'source':'Prometheus','data':metrics}
        e['E6'] = {'source':'Replica assessment','data':agent.replica_assessment(metrics)}
    progress.write('Loki logs...')
    e['E7'] = {'source':'Loki','data':agent.collect_logs(NS,name,kind)}
    progress.write('Jaeger traces...')
    e['E8'] = {'source':'Jaeger','data':agent.collect_traces(NS,name,kind)}
    return e


def stream_answer(question, route, context):
    started=time.monotonic()
    status='failed'
    metadata={}
    try:
        yield from _stream_answer(question,route,context,metadata)
        status='incomplete' if metadata.get('done_reason')=='length' else 'success'
    finally:
        mon.record('chatbot',status,time.monotonic()-started,metadata)

def _stream_answer(question, route, context, metadata):
    system = agent.SYSTEM_PROMPT + '\nAnswer the current question directly, using evidence IDs. Do not treat prior chat as live evidence. No action was executed. Explicitly distinguish unavailable data from healthy state. For cluster upgrade checks report unknown checks and coverage. Do not claim namespace audit covers the entire cluster.'
    payload={'model':agent.MODEL,'stream':True,'messages':[{'role':'system','content':system},{'role':'user','content':f'Question: {question}\nScope: {NS}\nRoute: {route}\nCurrent evidence:\n{context}'}],'options':{'temperature':0.1,'num_ctx':8192,'num_predict':900},'keep_alive':'2m'}
    # Buffer one line before redaction, rather than expose individual unredacted tokens.
    pending=''
    def clean(line):
        return re.sub(r'!\[([^\]]*)\]\([^)]*\)', r'[image omitted: \1]', agent.redact(line))
    with httpx.stream('POST',agent.OLLAMA_URL+'/api/chat',json=payload,timeout=httpx.Timeout(600,connect=10),trust_env=False) as response:
        response.raise_for_status()
        done=False
        for line in response.iter_lines():
            if not line: continue
            data=json.loads(line)
            if data.get('error'): raise RuntimeError('Ollama returned an error')
            pending+=data.get('message',{}).get('content','')
            while '\n' in pending:
                chunk,pending=pending.split('\n',1)
                yield clean(chunk)+'\n'
            if data.get('done'):
                done=True
                metadata.update(data)
                if pending: yield clean(pending)
                if data.get('done_reason')=='length': yield '\n\n[Model response truncated.]'
                break
        if not done: raise RuntimeError('Ollama stream ended without completion')


if 'aiops_chat' not in st.session_state: st.session_state.aiops_chat=[]
if 'aiops_target' not in st.session_state: st.session_state.aiops_target=None
with st.sidebar:
    st.markdown('**Chat controls**')
    st.write('Model: '+agent.MODEL)
    st.link_button('Open Radar','http://localhost:9280')
    if st.button('Clear chat'):
        st.session_state.aiops_chat=[]
        st.session_state.aiops_target=None
        st.rerun()
    st.caption('Upgrade readiness is cluster-wide. Kafka metrics are scoped to messaging. Other routes use the configured logistics namespace.')

st.info('Ask about unhealthy pods, order-service, CPU/memory, Kafka lag, security or upgrade readiness. Recommendations are not executed.')
for message in st.session_state.aiops_chat:
    with st.chat_message(message['role']):
        st.markdown(message['text'])
        if message.get('evidence'):
            with st.expander('Evidence supplied to model'):
                st.code(message['evidence'],language='text')
            st.download_button('Download answer',message['text'],file_name='aiops-chat-analysis.md',key='download-'+str(message['id']))

q=st.chat_input('Ask about your Kubernetes cluster',max_chars=1000)
if q:
    history=st.session_state.aiops_chat
    q=agent.redact(q)
    history.append({'role':'user','text':q})
    with st.chat_message('user'): st.markdown(q)
    with st.chat_message('assistant'):
        evidence=''
        try:
            with st.status('Collecting live evidence',expanded=True) as progress:
                route=plan(q,inventory(),st.session_state.aiops_target)
                progress.write('Selected route: '+route['mode'])
                mode=route['mode']
                if mode in ('blocked','clarify','unknown'):
                    answer={'blocked':'This chatbot is read-only. No change was executed.','clarify':'Multiple matching resources: '+str(route.get('targets'))+'. Specify one exact resource name.','unknown':'Resource not found in current inventory: '+str(route.get('target'))}[mode]
                    progress.update(label='No investigation executed',state='complete')
                else:
                    if mode=='target': st.session_state.aiops_target=(route['kind'],route['name'])
                    data=collect(route,progress)
                    evidence=agent.prepare_context(data) if mode=='target' else bounded(data,agent.redact)
                    progress.update(label='Evidence collection finished; generating AI answer',state='complete',expanded=False)
                    answer=None
            if answer is None:
                with st.spinner('Ollama inference; response streams as lines arrive'):
                    answer=st.write_stream(stream_answer(q,route,evidence))
                if not isinstance(answer,str) or not answer.strip():
                    answer='No AI response received; inspect the evidence and retry.'
                    st.warning(answer)
            else: st.markdown(answer)
        except Exception as exc:
            answer='Investigation incomplete: '+agent.redact(str(exc))
            st.error(answer)
        if evidence:
            with st.expander('Evidence supplied to model'):
                st.code(evidence,language='text')
        history.append({'role':'assistant','text':answer,'evidence':evidence,'id':uuid.uuid4().hex})
        # Keep bounded session history; no persistent chat database.
        st.session_state.aiops_chat=history[-20:]
        if evidence:
            st.download_button('Download answer',answer,file_name='aiops-chat-analysis.md',key='latest-download')
