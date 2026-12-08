
import unittest

from pq_transaction_signature import (
    ALGORITHMS,
    canonical_transaction,
    run_signature_test,
)


class TestPQTransactionSignature(unittest.TestCase):

    def test_original_transaction_signature_verifies(self):
        result = run_signature_test()
        self.assertTrue(result["original_signature_accepted"])

    def test_modified_transaction_is_rejected(self):
        result = run_signature_test()
        self.assertTrue(result["modified_transaction_rejected"])

    def test_canonical_json_is_independent_of_key_order(self):
        first = {"amount": 100, "network": "local"}
        second = {"network": "local", "amount": 100}

        self.assertEqual(
            canonical_transaction(first),
            canonical_transaction(second),
        )

    def test_modified_message_fails_verification(self):
        result = run_signature_test()
        self.assertTrue(result["modified_transaction_rejected"])

    def test_all_three_variants_accept_original_and_reject_tampering(self):
        for name, algorithm in ALGORITHMS.items():
            with self.subTest(algorithm=name):
                result = run_signature_test(name, algorithm)
                self.assertTrue(
                    result["original_signature_accepted"]
                )
                self.assertTrue(
                    result["modified_transaction_rejected"]
                )
                self.assertEqual(result["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
