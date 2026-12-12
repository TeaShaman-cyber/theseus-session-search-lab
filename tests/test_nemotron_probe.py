import pathlib
import sys
import unittest

P = pathlib.Path(__file__).resolve().parents[1] / "experiments/016-multilingual-ranking"
sys.path.insert(0, str(P))
from nemotron_probe import MODEL, DIM, request_body, admit

class NemotronProbeTest(unittest.TestCase):
    def response(self):
        return {"model": MODEL, "data": [
            {"index": 1, "embedding": [0.0, 1.0] + [0.0] * (DIM-2)},
            {"index": 0, "embedding": [1.0, 0.0] + [0.0] * (DIM-2)}
        ], "usage": {"prompt_tokens": 8, "total_tokens": 8, "cost": 0}}

    def test_exact_free_route_and_mode(self):
        for kind, mode in (("doc", "passage"), ("query", "query")):
            body = request_body(kind, ["synthetic"])
            self.assertEqual(body["model"], MODEL)
            self.assertEqual(body["input_type"], mode)
            self.assertFalse(body["provider"]["allow_fallbacks"])
            self.assertEqual(body["provider"]["max_price"]["prompt"], 0)
        with self.assertRaises(ValueError):
            request_body("other", ["synthetic"])

    def test_admit_and_reorder(self):
        vectors = admit(self.response(), 2)
        self.assertEqual([x[:2] for x in vectors], [[1.0, 0.0], [0.0, 1.0]])

    def test_provider_normalized_name_requires_zero_cost(self):
        r = self.response()
        r.update(model=MODEL.removesuffix(":free"), provider="Nvidia")
        self.assertEqual(len(admit(r, 2)), 2)
        del r["usage"]["cost"]
        with self.assertRaises(ValueError):
            admit(r, 2)

    def test_reject_invalid_receipts(self):
        for change in (
            lambda x: x.update(model="other"),
            lambda x: x["data"][0].update(index=0),
            lambda x: x["data"][0].update(embedding=[1]),
            lambda x: x["usage"].update(cost=0.01),
            lambda x: x["usage"].update(prompt_tokens=-1),
            lambda x: x["data"][0]["embedding"].__setitem__(2, float("nan")),
        ):
            r = self.response()
            change(r)
            with self.assertRaises(ValueError):
                admit(r, 2)

    def test_exact_archive(self):
        import hashlib
        import json
        from nemotron_probe import replay
        from nemotron_audit import audit
        root=P/"nemotron-result"
        manifest=(root/"SHA256SUMS").read_bytes()
        self.assertEqual(hashlib.sha256(manifest).hexdigest(), "5a3b7eacfd6e196be16c45752ea35b4f1257b589e5ed3d78b419130e7c4993d6")
        for line in manifest.decode().splitlines():
            expected,name=line.split("  ",1)
            self.assertEqual(hashlib.sha256((root/name).read_bytes()).hexdigest(),expected)
        self.assertEqual(replay(root),json.loads((root/"summary.json").read_bytes()))
        self.assertEqual(audit(root),json.loads((root/"audit.json").read_bytes()))

    def test_cli_rejects_arbitrary_output_path(self):
        import subprocess
        result=subprocess.run([sys.executable, '-B', str(P/'nemotron_probe.py'), 'verify', str(P/'nemotron-result')],capture_output=True)
        self.assertNotEqual(result.returncode,0)
