import unittest, tempfile
from pathlib import Path
from unittest.mock import patch
import remediation_core as r
D={'metadata':{'uid':'u','resourceVersion':'42','generation':1},'spec':{'replicas':1,'template':{'metadata':{}}},'status':{'observedGeneration':1,'availableReplicas':1,'updatedReplicas':1}}
class Tests(unittest.TestCase):
 def test_invalid(self):
  for name in ['-x','foo;bar','../x']:
   with self.assertRaises(ValueError): r.name_ok(name)
 def test_action(self):
  with self.assertRaises(ValueError): r.prepare('test','delete')
 def test_scale_bounds(self):
  with self.assertRaises(ValueError): r.prepare('test','scale',0)
 @patch.object(r,'get',return_value=D)
 def test_restart(self,g):
  p=r.prepare('test','restart'); self.assertEqual(p['patch'][0]['value'],'u'); self.assertIn('--context kind-enterprise-k8s',r.command(p))
  with self.assertRaises(ValueError): r.execute(p,'wrong','reason')
 @patch.object(r,'get',return_value=D)
 @patch.object(r,'run',return_value='{"items":[{"spec":{"scaleTargetRef":{"kind":"Deployment","name":"test"}}}]}')
 def test_hpa(self,run,get):
  with self.assertRaises(ValueError): r.prepare('test','scale',2)
 @patch.object(r,'get',return_value=D)
 @patch.object(r,'run',return_value='ok')
 def test_execute(self,run,get):
  with tempfile.TemporaryDirectory() as td, patch.object(r,'DB',Path(td)/'audit.db'):
   p=r.prepare('test','restart'); self.assertEqual(r.execute(p,'APPROVE test','lab'),'rollout_ready'); self.assertEqual(r.history()[0]['status'],'rollout_ready')
   with self.assertRaises(Exception): r.execute(p,'APPROVE test','lab')
if __name__=='__main__': unittest.main()
