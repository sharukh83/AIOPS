import sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from aiops.observability import metrics as m
from prometheus_client import CollectorRegistry, generate_latest

class Tests(unittest.TestCase):
    def test_aggregation(self):
        with tempfile.TemporaryDirectory() as td, patch.object(m,'DB',Path(td)/'metrics.db'):
            m.record('agent','success',7,{'eval_count':100,'eval_duration':2000000000})
            m.record('agent','success',15,{'eval_count':50,'eval_duration':1000000000})
            m.record('agent','failed',9)
            m.record('invalid','success',5)
            reg=CollectorRegistry();reg.register(m.DurableCollector())
            self.assertEqual(reg.get_sample_value('aiops_operations_total',{'source':'agent','status':'success'}),2)
            self.assertEqual(reg.get_sample_value('aiops_ollama_output_tokens_total',{'source':'agent'}),150)
            self.assertEqual(reg.get_sample_value('aiops_ollama_eval_seconds_total',{'source':'agent'}),3)
            self.assertEqual(reg.get_sample_value('aiops_operation_duration_seconds_bucket',{'source':'agent','status':'success','le':'10'}),1)
            self.assertEqual(reg.get_sample_value('aiops_metrics_storage_up'),1)
            self.assertIn(b'aiops_operation_duration_seconds_count',generate_latest(reg))
    def test_storage_failure(self):
        with patch.object(m,'connect',side_effect=OSError):
            m.record('agent','success',1)
            reg=CollectorRegistry();reg.register(m.DurableCollector())
            self.assertEqual(reg.get_sample_value('aiops_metrics_storage_up'),0)
if __name__=='__main__': unittest.main()
