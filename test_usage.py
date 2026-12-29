import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from examples.usage.usage import instant, pace, summarize


class UsageTests(unittest.TestCase):
    def test_mixed_logs_and_repeated_snapshots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            worker = root / 'worker.jsonl'
            worker.write_text(json.dumps({
                'type': 'message', 'timestamp': 1000, 'id': 'one',
                'message': {'role': 'assistant', 'usage': {
                    'input': 11, 'output': 3, 'cacheRead': 8, 'cacheWrite': 4}}
            }) + '\n{unfinished')
            helper = root / 'helpers' / 'helper.jsonl'
            helper.parent.mkdir()
            helper.write_text('\n'.join(json.dumps({
                'type': 'assistant', 'timestamp': '1970-01-01T00:00:02Z',
                'message': {'id': 'two', 'usage': {
                    'input_tokens': 9, 'output_tokens': n, 'cache_read_input_tokens': 2}}
            }) for n in (1, 7)))
            rows, skipped = summarize([(1, worker), (2, root)], None)
            self.assertEqual(skipped, 1)
            self.assertEqual(rows[1], dict(calls=1, input=11, output=3, cacheRead=8, cacheWrite=4))
            self.assertEqual(rows[2], dict(calls=1, input=9, output=7, cacheRead=2, cacheWrite=0))
            rows, _ = summarize([(1, root)], instant('1970-01-01T00:00:02+00:00'))
            self.assertEqual(rows[1]['input'], 9)

    def test_bad_update_does_not_erase_valid_usage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / 'archive.jsonl'
            archive.mkdir()
            (archive / 'worker.jsonl').write_text('\n'.join(json.dumps({
                'type': 'assistant', 'timestamp': 1000,
                'message': {'id': 'same', 'usage': {'input_tokens': value}}
            }) for value in (100, None, False, '', [])))
            rows, skipped = summarize([(1, root)], None)
            self.assertEqual(rows[1]['input'], 100)
            self.assertEqual(skipped, 4)

    def test_bad_time_and_deep_json(self):
        with self.assertRaises(ValueError):
            instant(False)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'worker.jsonl'
            path.write_text('[' * 5000 + ']' * 5000)
            self.assertEqual(summarize([(1, path)], None), ({}, 1))
            with patch('os.scandir', side_effect=PermissionError), self.assertRaises(PermissionError):
                summarize([(1, path.parent)], None)

    def test_pace_is_from_readings_not_tokens(self):
        self.assertEqual(pace(20, 40, 4, 12), (5, 5, 100))
        self.assertEqual(pace(0, 20, 2, 12)[2], 140)
        for args in [(30, 20, 1, 1), (1, 2, 0, 1), (1, 2, 1, 0), (1, 101, 1, 2)]:
            with self.assertRaises(ValueError):
                pace(*args)
