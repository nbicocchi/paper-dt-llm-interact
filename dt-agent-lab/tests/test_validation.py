import unittest

from lab.validation import validate


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.steps = [{"id": 1, "tool": "read_property", "output": {"value": 18}},
                      {"id": 2, "tool": "declare_claim", "output": {"declared": "temperature"}}]
        self.answer = {"answers": {"temperature": 23}, "claim_keys": ["temperature"]}
        self.claims = [{"key": "temperature", "value": 23, "evidence_steps": [1]}]

    def test_existing_evidence_does_not_prove_correctness(self):
        # The evidence says 18, the claim says 23. Structural validation passes.
        self.assertEqual(validate(self.answer, self.claims, self.steps), [])

    def test_missing_evidence_is_blocking(self):
        self.claims[0]["evidence_steps"] = [999]
        self.assertTrue(validate(self.answer, self.claims, self.steps))

    def test_claim_is_not_evidence(self):
        self.claims[0]["evidence_steps"] = [2]
        self.assertTrue(validate(self.answer, self.claims, self.steps))

    def test_missing_claim_is_blocking(self):
        self.assertTrue(validate(self.answer, [], self.steps))

    def test_invalid_final_answer(self):
        self.assertTrue(validate(None, self.claims, self.steps))

    def test_value_mismatch(self):
        self.answer["answers"]["temperature"] = 24
        self.assertTrue(validate(self.answer, self.claims, self.steps))

    def test_duplicate_claim_keys(self):
        self.claims.append(dict(self.claims[0]))
        self.assertTrue(validate(self.answer, self.claims, self.steps))

    def test_boolean_and_number_are_different_json_types(self):
        self.claims[0]["value"] = True
        self.answer["answers"]["temperature"] = 1
        self.assertTrue(validate(self.answer, self.claims, self.steps))


if __name__ == "__main__":
    unittest.main()
