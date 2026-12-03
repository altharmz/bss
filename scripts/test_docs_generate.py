"""Tests for the API reference generator's conventions check."""

import unittest

from docs.generate import Failure, check_conventions


class ConventionsTests(unittest.TestCase):
    def test_blanket_absence_claims_fail_for_served_resources(self):
        pages = {
            "tmf622-product-ordering": [
                {"spec_op": {"path": "/hub/{id}"}},
                {"spec_op": {"path": "/cancelProductOrder"}},
            ],
        }
        for rule, resource in [
            ("no `/hub` or listeners", "hub"),
            ("no cancelProductOrder", "cancelProductOrder"),
        ]:
            with self.subTest(rule=rule), self.assertRaisesRegex(Failure, f"no {resource}"):
                check_conventions(f"| {rule} | code | evidence |", pages)

    def test_absence_claim_can_describe_subscriber_paths(self):
        pages = {"tmf622-product-ordering": [{"spec_op": {"path": "/hub"}}]}
        check_conventions("| no `/listener` routes | code | evidence |", pages)


if __name__ == "__main__":
    unittest.main()
