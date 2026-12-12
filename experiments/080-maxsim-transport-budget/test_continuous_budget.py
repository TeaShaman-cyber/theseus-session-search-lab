import unittest
from continuous_job_meter import admit, checkpoint_observer

class BudgetTest(unittest.TestCase):
    def test_exact_limit_accepted(self):
        admit(90, 10, 100)

    def test_exceeding_limit_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "RESOURCE_BUDGET_LIMIT"):
            admit(90, 11, 100)

    def test_checkpoint_only_observed_after_durable_persist(self):
        events = []
        persist = checkpoint_observer(lambda n, r: events.append(("persist", n)), lambda n, r: events.append(("observed", n)))
        persist("checkpoint", {})
        self.assertEqual(events, [("persist", "checkpoint"), ("observed", "checkpoint")])

    def test_failed_persist_not_observed(self):
        events = []
        def fail(n, r):
            raise ValueError("READBACK")
        persist = checkpoint_observer(fail, lambda n, r: events.append(n))
        with self.assertRaisesRegex(ValueError, "READBACK"):
            persist("checkpoint", {})
        self.assertEqual(events, [])
