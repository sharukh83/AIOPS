import unittest
from receiver import job_for

class Test(unittest.TestCase):
    def test_filter(self):
        a = {'status':'firing','labels':{'namespace':'logistics-dev','aiops':'enabled','pod':'demo-123','alertname':'Test'},'startsAt':'2026-12-05T00:00:00Z'}
        key, args = job_for(a)
        self.assertEqual(key, job_for(a)[0])
        self.assertEqual(args[-4:], ['--kind','pod','--name','demo-123'])
        a['status']='resolved'
        self.assertIsNone(job_for(a))
        a['status']='firing'
        a['labels']['namespace']='other'
        self.assertIsNone(job_for(a))

if __name__ == '__main__': unittest.main()
