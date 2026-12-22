"""PaidPlan product-v3 compatibility using only synthetic SDK vectors."""

import unittest
from dataclasses import replace

from zipmerge.core.licensing import LicensePolicy, verify_grant
from tests.test_updates import FIXTURE


class GrantTests(unittest.TestCase):
    def setUp(self):
        self.policy = LicensePolicy(FIXTURE["license"], "1.x", 100, 5, 36, True, 4, 48)
        self.device = self.policy.device_digest(b"synthetic-device")
        self.grants = FIXTURE["grants"]

    def test_binding_clock_rollback_and_exact_expiry(self):
        for kind, envelope in self.grants.items():
            with self.subTest(kind=kind):
                g = verify_grant(envelope, self.policy, self.device)
                self.assertEqual(g.binding.kind, kind)
                self.assertEqual(g.offline_status(g.until-1, g.issued)[0], "valid")
                self.assertEqual(g.offline_status(g.until, g.issued)[0], "expired")
                self.assertEqual(g.offline_status(g.until-1, g.until)[0], "expired")
                self.assertEqual(g.offline_status(g.until-1, g.until-1, 1)[0], "expired")
                self.assertEqual(g.offline_status(g.issued, g.issued, 301)[0], "clock")
                with self.assertRaises(ValueError):
                    g.offline_status(g.issued, g.issued-1)
                with self.assertRaises(ValueError):
                    verify_grant(envelope, self.policy, self.device, expected=replace(g.binding, subject="b"*64))
                if kind == "trial":
                    self.assertEqual(g.until, g.ends)

    def test_untrusted_grants_and_wrong_policy(self):
        paid = self.grants["paid"]
        for bad in (None, {}, dict(paid, payload=paid["payload"]+" "), dict(paid, signature="f"*128)):
            with self.assertRaises(ValueError):
                verify_grant(bad, self.policy, self.device)
        with self.assertRaises(ValueError):
            verify_grant(paid, self.policy, self.policy.device_digest(b"another-fixture"))
        for kind, change in (("paid", dict(public_blob=FIXTURE["update"])), ("paid", dict(version="2.x")),
                             ("paid", dict(paid_hours=1)), ("trial", dict(trial_days=0)),
                             ("enterprise", dict(enterprise=False)), ("enterprise", dict(enterprise_seats=3))):
            with self.assertRaises(ValueError):
                verify_grant(self.grants[kind], replace(self.policy, **change), self.device)
