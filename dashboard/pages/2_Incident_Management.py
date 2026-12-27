import sys
from contextlib import closing
from pathlib import Path
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'incident_management'))
import store

st.set_page_config(page_title='Incident Management', layout='wide')
st.title('Incident Management | Logistics AIOps')
st.caption('Persistent local register | Human-verified incident lifecycle | No remediation')
st.sidebar.button('Refresh / import new reports')
try:
    with closing(store.connect()) as conn:
        added = store.import_reports(conn)
        records = store.rows(conn)
except Exception as exc:
    st.error(f'Incident database unavailable: {exc}')
    st.stop()
if added:
    st.success(f'Imported {added} new investigation report(s). Review before classifying.')
m = store.metrics(records)
cols = st.columns(5)
for col, label, value in zip(cols, ['Needs review','Active incidents','Resolved','MTTD (min)','MTTR (min)'], [m['review'],m['active'],m['resolved'],f"{m['mttd']:.1f}" if m['mttd'] is not None else 'N/A',f"{m['mttr']:.1f}" if m['mttr'] is not None else 'N/A']):
    col.metric(label,value)
st.caption(f"MTTD: verified onset to detection (n={m['mttd_n']}). MTTR: verified detection to resolution (n={m['mttr_n']}). Missing timestamps excluded. One record per report, not deduplicated across separate investigations.")
status = st.multiselect('Status', store.STATUSES, default=list(store.STATUSES))
severity = st.multiselect('Severity', store.SEVERITIES, default=list(store.SEVERITIES))
search = st.text_input('Search namespace, resource, question or incident ID').lower()
visible = [r for r in records if r['status'] in status and r['severity'] in severity and search in (' '.join(str(r[k]) for k in ('namespace','resource','question')) + f" INC-{r['id']:06d}").lower()]
if not visible:
    st.info('No matching records. Run an AI investigation and refresh this page.')
    st.stop()
st.dataframe([{'ID':f"INC-{r['id']:06d}",'Namespace':r['namespace'],'Resource':r['resource'],'Severity':r['severity'],'Status':r['status'],'Generated UTC':r['report_generated_at'],'Question':r['question']} for r in visible],hide_index=True,use_container_width=True)
choice = st.selectbox('Select investigation', [r['id'] for r in visible],format_func=lambda i:f'INC-{i:06d}')
r = next(x for x in visible if x['id']==choice)
st.subheader(f'INC-{choice:06d}')
st.caption('Review the evidence before marking this as a real incident. AI output is not verified fact.')
with st.form(f'edit-{choice}'):
    new_status=st.selectbox('Incident status',store.STATUSES,index=store.STATUSES.index(r['status']))
    new_severity=st.selectbox('Severity',store.SEVERITIES,index=store.SEVERITIES.index(r['severity']))
    resource=st.text_input('Affected resource (verified)',r['resource'])
    st.caption('Enter verified timestamps with timezone, e.g. 2026-12-05T10:00:00+00:00. Leave unknown values blank.')
    onset=st.text_input('Incident onset',r['onset_at'] or '')
    detected=st.text_input('Incident detected',r['detected_at'] or '')
    resolved=st.text_input('Incident resolved',r['resolved_at'] or '')
    notes=st.text_area('Operator notes / verified root cause',r['notes'])
    if st.form_submit_button('Save incident',type='primary'):
        try:
            with closing(store.connect()) as conn:
                store.update(conn,choice,new_status,new_severity,resource,onset,detected,resolved,notes)
            st.rerun()
        except Exception as exc:
            st.error(str(exc))
body=store.read_report(r['report_name'])
if body is not None:
    with st.expander('AI RCA report (unverified)',expanded=True):
        st.code(body,language='markdown')
        st.download_button('Download RCA',body,file_name=r['report_name'],mime='text/markdown')
else:
    st.warning('Original report unavailable; incident metadata remains in SQLite.')
ev=store.read_report(r['report_name'],evidence=True)
if ev is not None:
    with st.expander('Operational evidence (may contain sensitive data)'):
        st.code(ev,language='text')
