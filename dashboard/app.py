"""Local, read-only Kubernetes investigation dashboard."""
import json
import os
import subprocess
import sys
import time
import tempfile
import signal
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
    cmd = [sys.executable, '-u', str(AGENT), question, '--namespace', NS, '--kind', kind]
    if name:
        cmd += ['--name', name]
    fd, filename = tempfile.mkstemp(prefix='aiops-progress-', suffix='.log')
    try:
        with os.fdopen(fd, 'wb') as output:
            proc = subprocess.Popen(cmd, cwd=ROOT.parent, stdout=output,
                                    stderr=subprocess.STDOUT, start_new_session=True)
    except Exception:
        Path(filename).unlink(missing_ok=True)
        raise
    return {'proc': proc, 'log': filename, 'start': time.monotonic(),
            'before': {p.name for p in report_files()}, 'stop': '', 'stop_at': None,
            'finished': False, 'summary': '', 'output': '', 'elapsed': 0}


def stop_agent(job, reason):
    if job['proc'].poll() is None and not job['stop']:
        job['stop'] = reason
        job['stop_at'] = time.monotonic()
        try:
            os.killpg(job['proc'].pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def stage_from_output(output, finished=False):
    if finished:
        return 'Process finished'
    if '========== INCIDENT REPORT' in output:
        return 'Saving RCA report'
    if '[AI]' in output:
        return 'Ollama inference (may take several minutes on CPU)'
    if '[Prometheus]' in output:
        return 'Collecting Prometheus metrics'
    if '[MCP]' in output:
        return 'Collecting Radar MCP evidence'
    return 'Starting investigation'


@st.fragment(run_every=1)
def investigation_panel():
    job = st.session_state.get('job')
    if not job:
        return
    proc = job['proc']
    if not job['finished']:
        job['elapsed'] = int(time.monotonic() - job['start'])
        if job['elapsed'] >= 1200:
            stop_agent(job, 'Timed out after 20 minutes')
        if job['stop_at'] is not None and time.monotonic() - job['stop_at'] > 5 and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        with open(job['log'], 'rb') as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - 64000))
            job['output'] = f.read().decode('utf-8', errors='replace')
        code = proc.poll()
        if code is not None:
            job['finished'] = True
            Path(job['log']).unlink(missing_ok=True)
            if job['stop']:
                job['summary'] = job['stop']
            elif code:
                job['summary'] = f'Agent exited with code {code}'
            else:
                matches = [p for p in report_files() if p.name not in job['before']
                           and f'Report saved: {p}' in job['output']]
                if len(matches) == 1:
                    st.session_state['report'] = matches[0].name
                    job['summary'] = 'Investigation completed'
                else:
                    job['summary'] = 'Agent completed; check RCA history for the new report.'
            job['returncode'] = code
            st.rerun()
    st.caption(f"Elapsed: {job['elapsed']} seconds | {stage_from_output(job['output'], job['finished'])}")
    if not job['finished']:
        st.info(job['stop'] or 'Investigation running. Backend output updates automatically.')
        if st.button('Cancel investigation', disabled=bool(job['stop']), key='cancel-job'):
            stop_agent(job, 'Cancelled by user')
            st.rerun(scope='fragment')
    elif job['stop'] or job['returncode']:
        st.warning(job['summary'])
    else:
        st.success(job['summary'])
    with st.expander('Live backend console', expanded=not job['finished']):
        st.code(job['output'][-20000:] or 'Waiting for backend output...', language='text')
    if job['stop']:
        st.caption('The local agent was stopped or is stopping. An already submitted Ollama request may continue briefly.')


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
        active = bool(st.session_state.get('job') and not st.session_state['job']['finished'])
        if st.button('Investigate with AI', type='primary', disabled=active or not question.strip() or (mode != 'Namespace' and not name) or not AGENT.is_file()):
            try:
                st.session_state['job'] = run_agent(question.strip(), kind, name or '')
                st.session_state.pop('report', None)
                st.rerun()
            except (OSError, subprocess.SubprocessError) as exc:
                st.error(f'Investigation failed: {exc}')
        investigation_panel()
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
