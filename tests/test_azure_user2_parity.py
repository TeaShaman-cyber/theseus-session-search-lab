import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'experiments/033-azure-user2'))
from parity import compare, DIM


def basis(i):
    return [float(j==i) for j in range(DIM)]


class AzureUser2ParityTest(unittest.TestCase):
    def test_equal_vectors_pass(self):
        rows=[basis(0),basis(1),basis(0)]
        self.assertEqual(compare(rows,rows,2)['status'],'PASS')

    def test_different_vectors_fail(self):
        rows=[basis(0),basis(1),basis(0)]
        with self.assertRaises(ValueError):
            compare(rows,[basis(1),basis(0),basis(0)],2)

    def test_invalid_length_and_nonfinite_fail(self):
        rows=[basis(0),basis(1),basis(0)]
        for bad in ([basis(0)],[[float('nan')]*DIM,*rows[1:]],[[0.0]*DIM,*rows[1:]]):
            with self.assertRaises(ValueError):
                compare(rows,bad,2)

    def test_pilot_is_manual_no_retry_no_logs(self):
        import json
        from job_template import template
        e,j=template('adapter','probe','torch==2.8.0+cpu',json.dumps([basis(0)]))['resources']
        self.assertIsNone(e['properties']['appLogsConfiguration']['destination'])
        p=j['properties']
        self.assertEqual(p['configuration'],{'triggerType':'Manual','replicaTimeout':900,'replicaRetryLimit':0,'manualTriggerConfig':{'parallelism':1,'replicaCompletionCount':1}})
        c=p['template']['containers'][0]
        self.assertEqual(c['resources'],{'cpu':2,'memory':'4Gi'})
        self.assertNotIn('ingress',p['configuration'])
        compile(c['args'][1],'<bootstrap>','exec')
