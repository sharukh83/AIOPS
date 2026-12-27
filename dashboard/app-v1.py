"""Local, read-only Kubernetes investigation dashboard."""
import json
import os
import subprocess
import sys
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / '.env')
NS = os.getenv('K8S_NAMESPACE', 'logistics-dev')
CONTEXT = 'kind-enterprise-k8s'
REPORTS = ROOT / 'reports'
AGENT = ROOT / 'agent' / 'incident-agent.py'


def pod_rows(payload):
    rows = []
    for pod in payload.get('items', []):
        meta, status = pod.get('metadata', {}), pod.get('status', {})
        containers = status.get('containerStatuses', [])
        states = status.get('initContainerStatuses', []) + containers
        reasons = [s.get('state', {}).get('waiting', {}).get('reason') for s in states]
        reasons += [s.get('state', {}).get('terminated', {}).get('reason') for s in states if s.get('state', {}).get('terminated', {}).get('exitCode', 0) != 0]
        reasons = [r for r in reasons if r]
        phase = status.get('phase', 'Unknown')
        ready = any(c.get('type') == 'Ready' and c.get('status') == 'True' for c in status.get('conditions', []))
        issue = bool(reasons) or (phase not in ('Succeeded',) and (phase != 'Running' or not ready or bool(meta.get('deletionTimestamp'))))
        rows.append({'Pod': meta.get('name', ''), 'Phase': phase, 'Ready': ready, 'Restarts': sum(s.get('restartCount', 0) for s in states), 'Reason': ', '.join(reasons) or ('Terminating' if meta.get('deletionTimestamp') else ('NotReady' if issue else 'None observed')), 'Issue': issue})
    return sorted(rows, key=lambda r: (not r['Issue'], r['Pod']))


def kubectl_get(kind):
    proc = subprocess.run(['kubectl', '--context', CONTEXT, '-n', NS, 'get', kind, '-o', 'json', '--request-timeout=15s'], capture_output=True, text=True, timeout=25, check=True)
    return json.loads(proc.stdout)


def run_agent(question, kind, name):
    cmd = [sys.executable, str(AGENT), question, '--namespace', NS, '--kind', kind]
    if name:
        cmd += ['--name', name]
    return subprocess.run(cmd, cwd=ROOT.parent, capture_output=True, text=True, timeout=1200, check=False)


def report_files():
    return sorted((p for p in REPORTS.glob('incident-*.md') if p.is_file() and not p.is_symlink()), key=lambda p: p.stat().st_mtime, reverse=True)


def show_report(path):
    body = path.read_text(encoding='utf-8', errors='replace')
    st.markdown(body, unsafe_allow_html=False)
    st.download_button('Download RCA', body, file_name=path.name, mime='text/markdown', key='download-'+path.name)
    evidence = path.with_suffix('.evidence.txt')
    if evidence.is_file() and not evidence.is_symlink():
        with st.expander('Evidence supplied to Ollama'):
            st.code(evidence.read_text(encoding='utf-8', errors='replace'), language='text')


def main():
    st.set_page_config(page_title='Kubernetes AIOps', page_icon='\U0001f50e', layout='wide')
    st.title('Kubernetes AIOps | Logistics platform')
    st.caption(f'Read-only investigation | {CONTEXT} | {NS}')
    st.sidebar.link_button('Open Radar dashboard', 'http://localhost:9280')
    st.sidebar.link_button('Open Grafana', 'http://localhost:3000')
    st.sidebar.warning('AI findings require human verification. No remediation is executed.')
    st.sidebar.button('Refresh Kubernetes status')
    pods, deployments = [], []
    inventory_ok = False
    try:
        pods = pod_rows(kubectl_get('pods'))
        deployments = sorted(d['metadata']['name'] for d in kubectl_get('deployments').get('items', []))
        inventory_ok = True
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
        st.error(f'Kubernetes inventory unavailable: {exc}. Check WSL kubectl and context.')
    tab, history = st.tabs(['Live investigation', 'RCA history'])
    with tab:
        if inventory_ok:
            cols = st.columns(3)
            cols[0].metric('Pods observed', len(pods))
            cols[1].metric('Pods needing review', sum(p['Issue'] for p in pods))
            cols[2].metric('Ready pods', sum(p['Ready'] for p in pods))
            only = st.checkbox('Show only pods needing review', value=True)
            visible = [p for p in pods if p['Issue'] or not only]
            if visible:
                st.dataframe(visible, hide_index=True, use_container_width=True)
            else:
                st.info('No matching pods observed. This does not establish end-to-end health.')
        st.subheader('Investigate with AI')
        mode = st.radio('Scope', ['Pod', 'Deployment', 'Namespace'], horizontal=True)
        kind = mode.lower() if mode != 'Namespace' else 'deployment'
        options = [p['Pod'] for p in pods] if mode == 'Pod' else deployments
        name = st.selectbox('Resource', options, index=0 if options else None, key='target-'+mode) if mode != 'Namespace' else ''
        question = st.text_area('Investigation question', 'Identify current issues using observed evidence. Distinguish historical warnings from active failures and recommend verification steps.', max_chars=2000)
        if st.button('Investigate with AI', type='primary', disabled=not question.strip() or (mode != 'Namespace' and not name) or not AGENT.is_file()):
            try:
                before = set(report_files())
                with st.spinner('Collecting evidence and running local Ollama inference...'):
                    result = run_agent(question.strip(), kind, name or '')
                if result.returncode:
                    st.error(f'Agent exited with code {result.returncode}')
                    st.code((result.stderr or result.stdout)[-12000:])
                else:
                    new = [p for p in report_files() if p not in before]
                    # Match the exact path printed by the agent rather than guessing from history.
                    matches = [p for p in new if f'Report saved: {p}' in result.stdout]
                    if len(matches) == 1:
                        st.session_state['report'] = matches[0].name
                    else:
                        st.warning('Agent completed but a unique new report could not be identified. Check RCA history.')
                    with st.expander('Agent output'):
                        st.code(result.stdout[-20000:])
            except (OSError, subprocess.SubprocessError) as exc:
                st.error(f'Investigation failed: {exc}')
        selected = st.session_state.get('report')
        if selected:
            found = next((p for p in report_files() if p.name == selected), None)
            if found:
                st.subheader('Latest investigation from this session')
                show_report(found)
    with history:
        files = report_files()
        if files:
            choice = st.selectbox('Saved reports', [p.name for p in files])
            # Separate widget namespace for the history view.
            path = next(p for p in files if p.name == choice)
            body = path.read_text(encoding='utf-8', errors='replace')
            st.markdown(body, unsafe_allow_html=False)
            st.download_button('Download historical RCA', body, file_name=path.name, mime='text/markdown', key='history-download')
            ev = path.with_suffix('.evidence.txt')
            if ev.is_file() and not ev.is_symlink():
                with st.expander('Historical evidence'):
                    st.code(ev.read_text(encoding='utf-8', errors='replace'))
        else:
            st.info('No saved reports found.')


if __name__ == '__main__':
    main()
