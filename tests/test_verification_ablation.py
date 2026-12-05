import copy
import unittest
from eval.compare_without_verification import compare


def row(name, gold, before, after):
    item = lambda pair: dict(zip(['category', 'sub_category'], pair))
    return {'image_name': name, 'image_sha256': name, 'gold': item(gold),
            'pred': item(after), 'error_type': None,
            'verification_trace': [{'prediction_before': item(before)}]}


class AblationTests(unittest.TestCase):
    def setUp(self):
        self.rows = [row('a', ('카드', '카드'), ('카드', '카드'), ('전자기기', '태블릿')),
                     row('b', ('전자기기', '태블릿'), ('카드', '카드'), ('전자기기', '태블릿'))]

    def test_scores_before_verifier_even_when_final_predictions_differ(self):
        report = compare(self.rows, list(reversed(self.rows)))
        self.assertEqual(report['joint']['joint']['correct'], 1)
        self.assertAlmostEqual(report['joint']['joint']['macro_f1'], 1 / 3)
        self.assertEqual(report['joint'], report['hierarchical'])

    def test_rejects_mismatched_images_gold_and_failed_rows(self):
        for field, value in [('image_sha256', 'different'), ('gold', {'category':'가방','sub_category':'가방'}),
                             ('error_type', 'APIError'), ('verification_trace', [])]:
            with self.subTest(field=field):
                changed = copy.deepcopy(self.rows)
                changed[0][field] = value
                with self.assertRaises(ValueError):
                    compare(self.rows, changed)
        for changed in [self.rows[:1], self.rows + [self.rows[0]], []]:
            with self.assertRaises(ValueError):
                compare(self.rows, changed)


if __name__ == '__main__':
    unittest.main()
