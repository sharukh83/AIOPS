import importlib.util
from pathlib import Path
import streamlit as st
engine = Path(__file__).resolve().parents[2] / 'remediation' / 'remediation_core.py'
spec = importlib.util.spec_from_file_location('aiops_remediation_engine', engine)
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)
st.set_page_config(page_title='AI Remediation',layout='wide')
st.title('Human-approved AI remediation')
st.caption('KIND lab only | logistics-dev | No automatic execution')
st.warning('Review chatbot evidence first. Restart and scale can disrupt traffic; GitOps may revert changes. Use a disposable deployment for testing.')
try: names=r.inventory()
except Exception as e: st.error(str(e)); st.stop()
if not names: st.info('No deployments'); st.stop()
name=st.selectbox('Deployment',names)
action=st.selectbox('Reviewed corrective action',['restart','scale'])
replicas=st.number_input('Desired replicas',1,3,2) if action=='scale' else None
if st.button('Generate and dry-run plan'):
    st.session_state.pop('remediation_plan',None)
    try:
        p=r.prepare(name,action,replicas); r.dry_run(p); st.session_state.remediation_plan=p
    except Exception as e: st.error(str(e))
p=st.session_state.get('remediation_plan')
if p:
    st.subheader('Reviewed command (expires after 5 minutes)')
    st.code(r.command(p),language='bash')
    st.write('Target:',p['name'],'Action:',p['action'],'Current replicas:',p['before'],'Requested replicas:',p['replicas'])
    if (name,action,replicas)!=(p['name'],p['action'],p['replicas']): st.warning('Selection changed; generate a new plan.')
    else:
        with st.form('approve_'+p['id']):
            reason=st.text_area('Evidence / reason / incident ID')
            approval=st.text_input('Type APPROVE '+p['name'])
            submit=st.form_submit_button('Execute reviewed command')
        if submit:
            st.session_state.pop('remediation_plan',None)
            try:
                with st.spinner('Applying and checking rollout...'): result=r.execute(p,approval,reason)
                st.write('Result:',result)
                st.info('Verify application health and metrics independently. Do not retry an unknown outcome without inspection.')
            except Exception as e: st.error(str(e))
st.subheader('Local audit history')
st.dataframe(r.history(),use_container_width=True)
