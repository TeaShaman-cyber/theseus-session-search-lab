import json
from pathlib import Path
import sys
import unittest
P=Path(__file__).resolve().parents[1]/'experiments/021-paraphrase-retrieval'
sys.path.insert(0,str(P))
from azure_probe import compare, translations

class AzureProbeTest(unittest.TestCase):
    def test_exact_replay(self):
        root=P/'azure-result'
        self.assertEqual(len(translations((root/'receipt.json').read_bytes())),20)
        self.assertEqual(compare(root),json.loads((root/'comparison.json').read_bytes()))
    def test_corrupt_receipt_rejected(self):
        raw=(P/'azure-result/receipt.json').read_bytes()
        with self.assertRaises(ValueError):
            translations(raw+b' ')
