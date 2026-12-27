import tempfile
import unittest
from pathlib import Path
from contextlib import closing
import store

class StoreTests(unittest.TestCase):
    def test_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            (p/'incident-20261204-181314.md').write_text('Namespace: logistics-dev\nQuestion: Check health\n')
            (p/'incident-20261204-181315-123456.md').write_text('Namespace: logistics-dev\nQuestion: Test failure\n')
            with closing(store.connect(p/'db.sqlite3')) as c:
                self.assertEqual(store.import_reports(c,p),2)
                self.assertEqual(store.import_reports(c,p),0)
                r=store.rows(c)[0]
                self.assertEqual(r['status'],'Needs review')
                self.assertIsNone(store.metrics(store.rows(c))['mttr'])
                store.update(c,r['id'],'Resolved','High','demo','2020-01-01T00:00:00Z','2020-01-01T00:05:00Z','2020-01-01T00:20:00Z','Verified')
                m=store.metrics(store.rows(c))
                self.assertEqual((m['mttd'],m['mttr']),(5,15))
                with self.assertRaises(ValueError):
                    store.update(c,r['id'],'Resolved','High','','','','','')
                self.assertIsNotNone(store.read_report(r['report_name'],folder=p))
                with self.assertRaises(ValueError): store.read_report('../secret',folder=p)
            with closing(store.connect(p/'db.sqlite3')) as c:
                self.assertEqual(store.rows(c)[0]['status'],'Resolved')

if __name__=='__main__': unittest.main()
