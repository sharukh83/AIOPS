import unittest
from core import plan, tool_plan, unpack, bounded

class Tests(unittest.TestCase):
    inv=[('deployment','order-service'),('service','order-service'),('pod','order-service-123'),('deployment','shipment-service')]
    def test_target(self):
        self.assertEqual(plan('Why is order-service crashing?',self.inv),{'mode':'target','kind':'deployment','name':'order-service'})
        self.assertEqual(plan('Check service order-service',self.inv)['kind'],'service')
        self.assertEqual(plan('Check order-service-123',self.inv)['kind'],'pod')
    def test_followup(self):
        self.assertEqual(plan('What about its memory?',self.inv,('deployment','order-service'))['name'],'order-service')
    def test_unknown(self):
        self.assertEqual(plan('Check pod missing-pod',self.inv)['mode'],'unknown')
        self.assertEqual(plan('Compare order-service and shipment-service',self.inv)['mode'],'clarify')
    def test_routes(self):
        for q,mode in [('Which pods are unhealthy?','overview'),('Which workload consumes the most memory?','top'),('Check security','audit'),('Kafka lag','kafka'),('Can I upgrade to 1.35?','upgrade'),('Please restart order-service now','blocked')]:
            self.assertEqual(plan(q,self.inv)['mode'],mode)
    def test_scope(self):
        self.assertEqual(tool_plan({'mode':'top','sort':'memory'},'logistics-dev')[0][1]['namespace'],'logistics-dev')
        self.assertEqual(tool_plan({'mode':'upgrade','version':'1.35'},'logistics-dev')[0][1],{'target':'1.35'})
        self.assertIn('namespace="messaging"',tool_plan({'mode':'kafka'},'logistics-dev')[1][1]['query'])
    def test_unpack(self):
        self.assertEqual(unpack({'content':[{'type':'text','text':'{"count":0}'}]})['data'],{'count':0})
        self.assertEqual(unpack({'structuredContent':{'error':'unavailable'}})['status'],'error')
        self.assertEqual(unpack({'isError':True})['status'],'error')
    def test_bounds(self):
        self.assertIn('TRUNCATED',bounded({'E1':'x'*100},lambda x:x,10))
        self.assertNotIn('secret-value',bounded({'E1':'secret-value'},lambda x:x.replace('secret-value','[REDACTED]')))

if __name__=='__main__': unittest.main()
