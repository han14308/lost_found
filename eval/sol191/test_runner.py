"""Offline checks for evaluation failure handling and metric accounting."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import run as runner
from common import write, read
from gpt_eval_client import public_settings, create_client


class EvaluationTests(unittest.TestCase):
    def test_initial_pair_failure_does_not_schedule_remaining_images(self):
        calls = []
        def classify(arm, gold):
            calls.append((arm, gold['image_name']))
            return {'error_type': 'RateLimitError', 'http_status': 429}
        config = {'model': 'gpt-6-sol', 'api_key': 'not-a-real-key'}
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            write(output / 'annotations.json', [{'image_name': 'first.jpg'}, {'image_name': 'second.jpg'}])
            with patch.object(runner, 'OUT', output), patch.object(runner, 'prepare'), \
                 patch.object(runner, 'setup', return_value=(config, classify)), patch.object(runner, 'score'), \
                 contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit):
                    runner.run(4, 0)
            self.assertEqual(calls, [('baseline', 'first.jpg'), ('proposed', 'first.jpg')])
            self.assertNotIn('api_key', read(output / 'runtime.json')['settings'])

    def test_failed_predictions_are_included_in_metrics(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            gold = [{'image_name': f'{i}.jpg', 'category': c, 'sub_category': 'x'} for i, c in enumerate(['A', 'B'])]
            write(output / 'annotations.json', gold)
            write(output / 'runtime.json', {'model': 'gpt-6-sol'})
            for arm in runner.ARMS:
                (output / arm).mkdir()
                for i, g in enumerate(gold):
                    pred = {'category': 'A', 'sub_category': 'x'} if i == 0 else {'category': '', 'sub_category': ''}
                    write(output / arm / (g['image_name'] + '.json'), {'image_name': g['image_name'],
                        'pred': pred, 'error_type': None if i == 0 else 'APIError', 'seconds': 1.0})
            with patch.object(runner, 'OUT', output), contextlib.redirect_stdout(io.StringIO()):
                runner.score()
            result = read(output / 'comparison.json')
            self.assertFalse(result['complete'])
            for arm in runner.ARMS:
                self.assertEqual(result[arm]['completed'], 2)
                self.assertEqual(result[arm]['errors'], 1)
                self.assertEqual(result[arm]['major']['accuracy'], .5)
                self.assertEqual(result[arm]['major']['macro_f1'], .5)
                self.assertEqual(result[arm]['joint']['macro_f1'], .5)

    def test_missing_key_stops_and_public_settings_omit_secret(self):
        self.assertEqual(public_settings({'api_key': 'private', 'model': 'gpt-6-sol'}), {'model': 'gpt-6-sol'})
        with self.assertRaises(RuntimeError):
            create_client({'api_key': ''})


if __name__ == '__main__':
    unittest.main()
