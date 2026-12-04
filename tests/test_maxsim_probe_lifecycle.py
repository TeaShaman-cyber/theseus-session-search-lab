"""Reconcile only a collection owned by this disposable synthetic experiment."""

from pathlib import Path
import runpy
import unittest

cleanup = runpy.run_path(
    str(
        Path(__file__).resolve().parents[1]
        / "experiments/076-maxsim-mcp-live/lifecycle.py"
    )
)["cleanup_collection"]


class CollectionCleanupTest(unittest.TestCase):
    def test_ambiguous_creation_reconciled(self):
        names = {"owned", "unrelated"}

        def inventory():
            return sorted(names)

        def api(path, method):
            self.assertEqual((path, method), ("/collections/owned", "DELETE"))
            names.remove("owned")
            return True

        cleanup(api, inventory, ["unrelated"], "owned", attempted=True)
        self.assertEqual(names, {"unrelated"})

    def test_no_attempt_or_preexisting_never_deleted(self):
        def api(*args, **kwargs):
            self.fail("unexpected deletion")

        cleanup(api, lambda: ["owned"], ["owned"], "owned", attempted=False)
        with self.assertRaisesRegex(RuntimeError, "COLLECTION_OWNERSHIP"):
            cleanup(api, lambda: ["owned"], ["owned"], "owned", attempted=True)

    def test_cleanup_verifies_postcondition(self):
        with self.assertRaisesRegex(RuntimeError, "INVENTORY_RESTORE"):
            cleanup(
                lambda *a, **k: True, lambda: ["owned"], [], "owned", attempted=True
            )
