"""Integration tests for cooperative Git coordination, using only local repos."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "tools/pr/promotion-slot.py"
REF = "refs/heads/coordination/promotion-main"
HEAD = "a" * 40
BASE = "b" * 40


class PromotionSlotTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.remote = root / "remote.git"
        self.git(root, "init", "--bare", str(self.remote))
        self.clients = [root / name for name in ("one", "two")]
        for client in self.clients:
            self.git(root, "clone", "--quiet", str(self.remote), str(client))
            self.git(client, "config", "user.name", "Synthetic Agent")
            self.git(client, "config", "user.email", "test@example.invalid")

    def git(self, cwd, *args):
        return subprocess.check_output(
            ["git", *args], cwd=cwd, stderr=subprocess.PIPE, text=True
        ).strip()

    def slot(self, client, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args],
                              cwd=client, capture_output=True, text=True, timeout=20)

    def state(self, client):
        result = self.slot(client, "status")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def claim(self, client, pr):
        return self.slot(client, "claim", str(pr), HEAD, BASE)

    def test_claim_release_and_stale_release(self):
        one, two = self.clients
        self.assertEqual(self.state(one)["state"], "FREE")
        acquired = self.claim(one, 429)
        self.assertEqual(acquired.returncode, 0, acquired.stderr)
        held = json.loads(acquired.stdout)
        self.assertEqual(held["state"], "CLAIMED")
        self.assertEqual(held["pr"], 429)
        self.assertEqual(self.state(two), held)
        self.assertNotEqual(self.claim(two, 430).returncode, 0)
        self.assertNotEqual(self.slot(two, "release", "c" * 40).returncode, 0)
        self.assertEqual(self.state(two), held)
        released = self.slot(two, "release", held["revision"])
        self.assertEqual(released.returncode, 0, released.stderr)
        free = self.state(one)
        self.assertEqual(free["state"], "FREE")
        self.assertEqual(free["released_claim"], held["revision"])
        self.assertEqual(self.claim(two, 430).returncode, 0)
        self.assertNotEqual(self.slot(one, "release", held["revision"]).returncode, 0)
        self.assertEqual(self.state(one)["pr"], 430)
        self.assertEqual(self.git(self.remote, "rev-list", "--count", REF), "3")

    def test_two_independent_clients_cannot_both_claim(self):
        one, two = self.clients
        commands = [
            subprocess.Popen([sys.executable, str(SCRIPT), "claim", str(pr), HEAD, BASE],
                             cwd=client, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for client, pr in ((one, 429), (two, 430))
        ]
        for process in commands:
            self.addCleanup(lambda p=process: p.kill() if p.poll() is None else None)
        outputs = [process.communicate(timeout=20) for process in commands]
        winners = [json.loads(out[0]) for process, out in zip(commands, outputs)
                   if process.returncode == 0]
        self.assertEqual(len(winners), 1, outputs)
        self.assertEqual(self.state(one), winners[0])
        self.assertEqual(self.state(two), winners[0])
        self.assertEqual(self.git(self.remote, "rev-list", "--count", REF), "1")

    def test_same_pr_competing_claims_have_one_winner(self):
        one, two = self.clients
        commands = [
            subprocess.Popen(
                [sys.executable, str(SCRIPT), "claim", "429", HEAD, BASE],
                cwd=client, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            ) for client in (one, two)
        ]
        for process in commands:
            self.addCleanup(lambda p=process: p.kill() if p.poll() is None else None)
        outputs = [process.communicate(timeout=20) for process in commands]
        winners = [json.loads(out[0]) for process, out in zip(commands, outputs)
                   if process.returncode == 0]
        self.assertEqual(len(winners), 1, outputs)
        self.assertEqual(self.state(two), winners[0])
        self.assertEqual(self.git(self.remote, "rev-list", "--count", REF), "1")

    def test_new_client_recovers_claim_without_automatic_takeover(self):
        one, two = self.clients
        held = json.loads(self.claim(one, 429).stdout)
        # Discard the original client: the only coordination evidence is Git.
        recovered = self.state(two)
        self.assertEqual(recovered, held)
        self.assertNotEqual(self.claim(two, 430).returncode, 0)
        self.assertEqual(self.state(two), held)
        self.assertEqual(self.slot(two, "release", held["revision"]).returncode, 0)
        self.assertEqual(self.state(two)["state"], "FREE")

    def test_invalid_remote_record_fails_closed(self):
        one, two = self.clients
        self.git(one, "checkout", "-b", "broken-slot")
        (one / "slot.json").write_text('{"schema":1,"state":"FREE"}')
        self.git(one, "add", "slot.json")
        self.git(one, "commit", "-m", "malformed synthetic record")
        invalid = self.git(one, "rev-parse", "HEAD")
        self.git(one, "push", "origin", "HEAD:" + REF)
        self.assertNotEqual(self.slot(two, "status").returncode, 0)
        self.assertNotEqual(self.claim(two, 429).returncode, 0)
        self.assertEqual(self.git(self.remote, "rev-parse", REF), invalid)

    def test_invalid_claim_never_creates_slot(self):
        one, _ = self.clients
        self.assertNotEqual(self.slot(one, "claim", "0", HEAD, BASE).returncode, 0)
        self.assertNotEqual(self.slot(one, "claim", "429", "not-a-sha", BASE).returncode, 0)
        self.assertEqual(self.state(one), {"state": "FREE", "revision": None})

    def test_missing_remote_is_not_free(self):
        one, _ = self.clients
        self.git(one, "remote", "set-url", "origin", str(self.remote / "missing"))
        self.assertNotEqual(self.slot(one, "status").returncode, 0)


if __name__ == "__main__":
    unittest.main()
