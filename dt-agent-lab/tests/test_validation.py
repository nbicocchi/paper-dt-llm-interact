import unittest

from lab.assessment.validation import validate


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.steps = [{"id": 1, "tool": "read_property", "output": {"value": 18}},
                      {"id": 2, "tool": "declare_claim", "output": {"declared": "temperature"}}]
        self.answer = {"answers": {"temperature": 23}, "claim_keys": ["temperature"]}
        self.claims = [{"key": "temperature", "value": 23, "evidence_steps": [1]}]

    def test_existing_evidence_does_not_prove_correctness(self):
        # The evidence says 18, the claim says 23. Structural validation passes.
        self.assertEqual(validate(self.answer, self.claims, self.steps, 0.02), [])

    def test_missing_evidence_is_blocking(self):
        self.claims[0]["evidence_steps"] = [999]
        self.assertTrue(validate(self.answer, self.claims, self.steps, 0.02))

    def test_claim_is_not_evidence(self):
        self.claims[0]["evidence_steps"] = [2]
        self.assertTrue(validate(self.answer, self.claims, self.steps, 0.02))

    def test_missing_claim_is_blocking(self):
        self.assertTrue(validate(self.answer, [], self.steps, 0.02))

    def test_invalid_final_answer(self):
        self.assertTrue(validate(None, self.claims, self.steps, 0.02))

    def test_value_mismatch(self):
        self.answer["answers"]["temperature"] = 24
        self.assertTrue(validate(self.answer, self.claims, self.steps, 0.02))

    def test_duplicate_claim_keys(self):
        self.claims.append(dict(self.claims[0]))
        self.assertTrue(validate(self.answer, self.claims, self.steps, 0.02))

    def test_boolean_and_number_are_different_json_types(self):
        self.claims[0]["value"] = True
        self.answer["answers"]["temperature"] = 1
        self.assertTrue(validate(self.answer, self.claims, self.steps, 0.02))

    def test_numeric_comparison_uses_absolute_task_tolerance(self):
        for claim, answer, tolerance, accepted in (
            (2646.1209351540547, 2646.120935, 1.0, True),
            (21.33761726196919, 21.337617, 0.02, True),
            (20, 20.015, 0.02, True),
            (20, 20.025, 0.02, False),
            (2000, 2010, 1.0, False),
            (12, 12, 0, True),
            (12, 12.001, 0, False),
            (20, 20.125, 0.125, True),
        ):
            with self.subTest(claim=claim, answer=answer, tolerance=tolerance):
                self.claims[0]["value"] = claim
                self.answer["answers"]["temperature"] = answer
                issues = validate(self.answer, self.claims, self.steps, tolerance)
                self.assertEqual(not issues, accepted)

    def test_types_and_nonfinite_values_remain_strict_even_with_large_tolerance(self):
        for claim, answer in ((True, 1), (1, True), (False, True),
                              ("23", 23), (23, "23"), ("zone", "Zone"),
                              (float("inf"), 23), (23, float("nan"))):
            with self.subTest(claim=claim, answer=answer):
                self.claims[0]["value"] = claim
                self.answer["answers"]["temperature"] = answer
                self.assertTrue(validate(self.answer, self.claims, self.steps, 100))


if __name__ == "__main__":
    unittest.main()
