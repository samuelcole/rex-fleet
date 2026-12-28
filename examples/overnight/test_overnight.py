import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import overnight


def job(script, lane='bench', priority=0):
    return dict(argv=[sys.executable, '-c', script], lane=lane, priority=priority)


class Checks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_shared_queue(self):
        folder = self.root / 'bench'
        folder.mkdir()
        (folder / '0_1.wait').touch()  # stale ticket
        first, second, urgent = [overnight.Turn(self.root, job('', priority=n))
                                 for n in (0, 0, -1)]
        for turn in (first, second, urgent):
            self.addCleanup(turn.close)
            self.assertFalse(turn.advance())
        self.assertFalse(first.advance())
        self.assertTrue(urgent.advance())
        self.assertFalse(first.advance())
        urgent.close()
        self.assertFalse(second.advance())
        self.assertTrue(first.advance())
        first.close()
        self.assertTrue(second.advance())
        self.assertFalse(list(folder.glob('*.wait')))

    def execute(self, tracks, cap=None, window=5):
        end = time.time() + window
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            result = overnight.run(self.root, (tracks, end, end, cap), lambda: False)
        return result, [json.loads(line) for line in output.getvalue().splitlines()]

    def test_parallel_tracks_and_exit_codes(self):
        marker = str(self.root / 'ready')
        wait = f'import os,time\nwhile not os.path.exists({marker!r}): time.sleep(.01)'
        result, records = self.execute([
            (0, [job(wait), job('raise SystemExit(73)')]),
            (0, [job(f'open({marker!r}, "w").close()', lane='other')]),
        ])
        self.assertEqual(result, 1)
        self.assertEqual(sorted(r['code'] for r in records), [0, 0, 73])

    def test_invalid_load(self):
        with self.assertRaisesRegex(ValueError, 'max_load'):
            overnight.parse(dict(last_start='2030-01-01T01:00+00:00',
                                 stop='2030-01-01T02:00+00:00', max_load=False))

    def test_pressure_yields_ticket(self):
        queued = []

        def load():
            queued.append(bool(list(self.root.rglob('*.wait'))))
            return (0 if len(queued) == 1 else 2, 0, 0)

        with patch.object(overnight.os, 'getloadavg', side_effect=load), \
             patch.object(overnight.time, 'sleep'), contextlib.redirect_stderr(io.StringIO()):
            overnight.run(self.root, ([(0, [job('pass')])], float('inf'), float('inf'), 1),
                          lambda: len(queued) >= 3)
        self.assertEqual(queued, [False, True, False])

    def test_pressure_and_cutoff(self):
        with patch.object(overnight.os, 'getloadavg', return_value=(2, 0, 0)):
            result, records = self.execute([(0, [job('pass')])], cap=1, window=.2)
        self.assertEqual(result, 1)
        self.assertEqual(records[0]['status'], 'skipped')
        self.assertFalse(list(self.root.rglob('*.wait')))

    def test_stop_while_another_runner_waits(self):
        plan = self.root / 'plan.json'
        plan.write_text(json.dumps(dict(last_start='2099-01-01T02:00+00:00',
            stop='2099-01-01T03:00+00:00', tracks=[dict(start='2000-01-01T00:00+00:00',
            jobs=[job('pass')])])))
        held = overnight.Turn(self.root, job(''))
        self.addCleanup(held.close)
        held.advance()
        self.assertTrue(held.advance())
        with subprocess.Popen([sys.executable, overnight.__file__, plan, self.root],
                              stderr=subprocess.PIPE, text=True) as other:
            try:
                end = time.monotonic() + 5
                while not list(self.root.rglob('*.wait')) and time.monotonic() < end:
                    time.sleep(.02)
                self.assertTrue(list(self.root.rglob('*.wait')))
                result, records = self.execute([(0, [job('import time; time.sleep(30)', 'other'),
                                                     job('pass')])], window=.6)
                self.assertEqual(result, 1)
                self.assertEqual([r['code'] for r in records], [-9, None])
                self.assertIsNone(other.poll())
                held.close()
                self.assertEqual(json.loads(other.communicate(timeout=5)[1])['code'], 0)
            finally:
                if other.poll() is None:
                    other.kill()


if __name__ == '__main__':
    unittest.main()
