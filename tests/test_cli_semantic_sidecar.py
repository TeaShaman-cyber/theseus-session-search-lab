import pathlib
import sys
import unittest

P=pathlib.Path(__file__).resolve().parents[1]/"experiments/019-cli-semantic-sidecar"
sys.path.insert(0,str(P))
from probe import choose, measure, validate_groups

class SemanticCliTest(unittest.TestCase):
    def test_candidate_order_and_distinct_text(self):
        groups=[dict(text="a",occurrences=[dict(session_id="s",message_id="a")]),
                dict(text="b",occurrences=[dict(session_id="s",message_id="b")])]
        self.assertEqual(choose(groups,[[1,0],[0,1]],[0,1],1),[groups[1]])
        with self.assertRaises(ValueError):
            choose(groups,[[1,0]],[1,0],2)

    def test_duplicate_occurrences_do_not_inflate_gold(self):
        groups=[dict(text="same",occurrences=[dict(session_id="s",message_id="a"),dict(session_id="t",message_id="copy")])]
        self.assertEqual(measure(groups,["a","b"])["hits"],1)
        self.assertFalse(measure(groups,["a","b"])["complete"])
        self.assertEqual(measure(groups,[])["noise"],1)

    def test_wrong_text_or_source_rejected(self):
        expected={("s","a"):"original"}
        group=dict(text="different",occurrence_count=1,occurrences=[dict(session_id="s",message_id="a")])
        with self.assertRaises(ValueError):
            validate_groups([group],expected)

    def test_frozen_fresh_fixture(self):
        from probe import fixture
        d=fixture()
        texts=[m["text"] for s in d["sessions"] for m in s["messages"]]
        self.assertEqual((len(texts),len(set(texts)),len(d["queries"])),(39,36,18))

    def test_archived_cli_replay(self):
        import hashlib
        import json
        import subprocess
        root=P/"result"
        manifest=(root/"SHA256SUMS").read_bytes()
        self.assertEqual(hashlib.sha256(manifest).hexdigest(),
                         "e93af8510634f89e221ce6e79e07d97fa08e07c1d1a9e2af50c4725668c24447")
        for line in manifest.decode().splitlines():
            expected,name=line.split("  ",1)
            self.assertEqual(hashlib.sha256((root/name).read_bytes()).hexdigest(),expected)
        self.assertEqual(subprocess.check_output([sys.executable,"-B",str(P/"audit.py")],timeout=90),
                         (root/"audit.json").read_bytes())
        d=json.loads((root/"result.json").read_bytes())
        self.assertEqual(d["summary"]["metrics"]["all"]["semantic"]["hits"],23)
        self.assertEqual(d["summary"]["metrics"]["all"]["anchor"]["hits"],26)
        self.assertEqual(d["summary"]["controls"]["absent"]["semantic"]["noise"],5)
