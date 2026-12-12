import copy
import unittest
from session_search.maxsim_matrix import DocumentSpec, build_point
from session_search.user2_windows import WINDOW_RECIPE
from orphan_recovery import recover_orphans


def point(k, value, generation):
    spec = DocumentSpec(k, 1)
    return build_point(spec, [{"start": 0, "end": 1, "vector": [value, (1-value**2)**0.5] + [0.0] * 382}],
                       generation, recipe=WINDOW_RECIPE)


class Store:
    def __init__(self, k, row):
        self.rows = {k: copy.deepcopy(row)}
        self.writes = 0

    def _read(self, keys):
        return {k: copy.deepcopy(self.rows[k]) for k in keys if k in self.rows}

    def _completed(self, method, path, body):
        assert method == "PUT" and path == "/points?wait=true&ordering=strong"
        self.writes += 1
        for row in body["points"]:
            self.rows[row["payload"]["text_sha"]] = copy.deepcopy(row)


class TestRecovery(unittest.TestCase):
    def setUp(self):
        self.key = "a" * 64
        self.old, _ = point(self.key, 0.125, "old-partial")
        self.new, self.identity = point(self.key, 0.25, "current-target")
        self.store = Store(self.key, self.old)
        self.archive = []
        self.items = [(self.identity, self.new)]

    def recover(self, committed=(), archive=None):
        return recover_orphans(self.store, "old-partial", "current-target",
                               self.items, set(committed),
                               archive or self.archive.append)

    def test_exact_orphan_archived_before_verified_replacement(self):
        def archive(rows):
            self.assertEqual(self.store.writes, 0)
            self.archive.append(rows)
        self.assertEqual(self.recover(archive=archive), 1)
        self.assertEqual(self.archive[0][self.key], self.old)
        self.assertEqual(self.store.rows[self.key], self.new)

    def test_committed_identity_never_replaced(self):
        with self.assertRaisesRegex(ValueError, "ORPHAN_COMMITTED"):
            self.recover(committed=[self.key])
        self.assertEqual(self.store.writes, 0)

    def test_other_generation_never_replaced(self):
        self.store.rows[self.key]["payload"]["generations"].append("ready")
        with self.assertRaisesRegex(ValueError, "ORPHAN_MEMBERSHIP"):
            self.recover()
        self.assertEqual(self.store.writes, 0)

    def test_corrupt_old_matrix_never_replaced(self):
        self.store.rows[self.key]["vector"] = self.new["vector"]
        with self.assertRaisesRegex(ValueError, "MATRIX_DIGEST"):
            self.recover()
        self.assertEqual(self.store.writes, 0)

    def test_archive_failure_never_writes(self):
        def fail(_):
            raise OSError("archive failed")
        with self.assertRaises(OSError):
            self.recover(archive=fail)
        self.assertEqual(self.store.writes, 0)
