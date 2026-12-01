"""Regression tests for explicit administrative revocation recovery."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from types import ModuleType
import unittest

# The registry is independent of HA; avoid importing the integration bootstrap.
package = ModuleType("intelbras_mfr")
package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components/intelbras_mfr")]
sys.modules[package.__name__] = package
from intelbras_mfr.registry import Registry, now
from intelbras_mfr.temporary_recovery import delete_retry_target, expire, unresolved
from intelbras_mfr.capacity import counts


class RetryTests(unittest.TestCase):
    def setUp(self):
        self.repo = Registry()
        self.row = dict(record_id="1"*32, generation=0, reference_id=50, credential_id=1,
                        state="confirmed", mode="scheduled", end_epoch=int(datetime.now(timezone.utc).timestamp())+3600)
        self.repo.data["temporary_pins"].append(self.row)
        self.old = self.repo.request_temporary_delete(self.row["record_id"])
        self.old["at"] = (datetime.now(timezone.utc)-timedelta(seconds=125)).isoformat()
        self.repo.set_operation_state(self.old["id"], "transport_accepted")
        self.assertTrue(expire(self.repo))

    def retry(self):
        return self.repo.request_temporary_delete_retry(self.old["id"], "admin")

    def confirmation(self, op):
        return dict(event="temporary_deleted", ieee_addr="0x0011223344556677",
                    application_confirmed=True, operation_id=op["id"], reference_id=50,
                    credential_id=1, observed_at=now())

    def test_success_preserves_history(self):
        snapshot = deepcopy(self.old)
        op = self.retry()
        self.assertNotEqual(op["id"], self.old["id"])
        self.assertEqual(op["retry_of"], self.old["id"])
        self.assertEqual(self.old, snapshot)
        self.assertEqual(self.row["state"], "confirmed")
        self.assertFalse(self.repo.apply_temporary_event(self.confirmation(self.old), "0x0011223344556677"))
        self.assertTrue(self.repo.apply_temporary_event(self.confirmation(op), "0x0011223344556677"))
        self.assertEqual(self.row["state"], "retired")
        self.assertEqual(self.old, snapshot)
        self.assertEqual(unresolved(self.repo.data), [])
        self.assertEqual(counts(self.repo.data)["temporary"], 0)

    def test_failed_dispatch_keeps_original(self):
        op = self.retry()
        self.repo.set_operation_state(op["id"], "failed")
        self.assertEqual(unresolved(self.repo.data), [self.old])
        self.assertIs(delete_retry_target(self.repo.data, self.old), self.row)
        self.repo.review_temporary_absent(self.old["id"], "admin")
        self.assertEqual(unresolved(self.repo.data), [])

    def test_second_timeout_can_retry_again(self):
        op = self.retry()
        self.repo.set_operation_state(op["id"], "inconclusive")
        self.assertEqual(unresolved(self.repo.data), [op])
        with self.assertRaises(ValueError):
            self.retry()
        next_op = self.repo.request_temporary_delete_retry(op["id"], "admin")
        self.assertTrue(self.repo.apply_temporary_event(self.confirmation(next_op), "0x0011223344556677"))
        self.assertEqual(unresolved(self.repo.data), [])

    def test_pending_and_unidentified_actor(self):
        with self.assertRaises(ValueError):
            self.repo.request_temporary_delete_retry(self.old["id"], "")
        self.retry()
        with self.assertRaises(ValueError):
            self.retry()

    def test_expired_or_consumed(self):
        self.row["end_epoch"] = 1
        with self.assertRaises(ValueError):
            self.retry()
        self.row["end_epoch"] = int(datetime.now(timezone.utc).timestamp())+3600
        self.row["consumed_at"] = now()
        with self.assertRaises(ValueError):
            self.retry()

    def test_slot_reuse(self):
        self.repo.data["temporary_pins"].append(dict(self.row, reference_id=51, record_id="2"*32))
        with self.assertRaises(ValueError):
            self.retry()

    def test_wrong_credential_confirmation(self):
        op = self.retry()
        wrong = dict(self.confirmation(op), credential_id=2)
        self.assertFalse(self.repo.apply_temporary_event(wrong, "0x0011223344556677"))
        self.assertEqual(self.row["state"], "confirmed")
        self.assertEqual(unresolved(self.repo.data), [self.old])


if __name__ == "__main__":
    unittest.main()
