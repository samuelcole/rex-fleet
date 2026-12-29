"""One-shot scheduler for trusted foreground commands on a local POSIX host."""

import argparse
import fcntl
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from datetime import datetime


def timestamp(value):
    date = datetime.fromisoformat(value)
    if date.tzinfo is None:
        raise ValueError("include a UTC offset on each time")
    return date.timestamp()


def parse(plan):
    last, stop = timestamp(plan['last_start']), timestamp(plan['stop'])
    if stop < last:
        raise ValueError('stop must not precede last_start')
    cap = plan.get('max_load')
    if cap is not None and (type(cap) not in (int, float) or not math.isfinite(cap) or cap < 0):
        raise ValueError('max_load must be a nonnegative number')
    tracks = []
    for track in plan['tracks']:
        start = timestamp(track['start'])
        if start >= last:
            raise ValueError('track start must precede last_start')
        jobs = track['jobs']
        if not isinstance(jobs, list) or not jobs:
            raise ValueError('provide a nonempty jobs list')
        for job in jobs:
            lane, argv = job['lane'], job['argv']
            if not isinstance(lane, str) or not lane.isidentifier():
                raise ValueError('use an identifier for each lane')
            if type(job.get('priority', 0)) is not int:
                raise ValueError('priority must be an integer')
            if not isinstance(argv, list) or not argv or not all(
                isinstance(arg, str) and '\0' not in arg for arg in argv
            ) or not argv[0]:
                raise ValueError('provide argv as a nonempty list of strings')
        tracks.append((start, jobs))
    if not tracks:
        raise ValueError('provide at least one track')
    return tracks, last, stop, cap


def lock(file):
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


class Turn:
    def __init__(self, root, job):
        self.folder = root / job['lane']
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.priority = job.get('priority', 0)
        self.ticket = self.slot = None

    def advance(self):
        # Serialize registration and admission, never the command itself.
        with (self.folder / 'guard').open('a') as guard:
            if not lock(guard):
                return False
            waiting = []
            for path in self.folder.glob('*.wait'):
                try:
                    with path.open('r+') as other:
                        if lock(other):  # owner exited without removing its ticket
                            path.unlink()
                        else:
                            waiting.append(tuple(map(int, path.stem.split('_'))))
                except FileNotFoundError:
                    continue  # cancelled while scanning
            if self.ticket is None:
                number = 1 + max((n for _, n in waiting), default=0)
                self.key = self.priority, number
                self.ticket = (self.folder / f'{self.priority}_{number}.wait').open('x')
                if not lock(self.ticket):
                    raise RuntimeError('could not lock new ticket')
                return False  # let other ready tracks register too
            if self.key != min(waiting):
                return False
            slot = (self.folder / 'slot').open('a')
            if not lock(slot):
                slot.close()
                return False
            self.slot = slot
            self.withdraw()
            return True

    def withdraw(self):
        if self.ticket:
            Path(self.ticket.name).unlink()
            self.ticket.close()
            self.ticket = None

    def close(self):
        self.withdraw()
        if self.slot:
            self.slot.close()


def kill(proc):
    # Never signal a saved PID after reaping its leader.
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()


def run(root, schedule, cancelled):
    tracks, last, stop, cap = schedule
    pending = dict(enumerate(tracks))
    turns, running = {}, {}
    results = []
    try:
        while pending:
            for index, (start, jobs) in list(pending.items()):
                job = jobs[0]
                code = None
                if index in running:
                    proc = running[index]
                    if cancelled() or time.time() >= stop:
                        kill(proc)
                    code = proc.poll()
                    if code is None:
                        continue
                    del running[index]
                    status = 'exit'
                elif cancelled() or time.time() >= last:
                    status = 'skipped'
                elif time.time() < start:
                    continue
                else:
                    if cap is not None and os.getloadavg()[0] > cap:
                        if index in turns:
                            turns.pop(index).close()  # yield to eligible runners
                        continue
                    if index not in turns:
                        turns[index] = Turn(root, job)
                    if not turns[index].advance():
                        continue
                    if cancelled() or time.time() >= last:
                        status = 'skipped'
                    else:
                        try:
                            running[index] = subprocess.Popen(
                                job['argv'], start_new_session=True, stdin=subprocess.DEVNULL,
                                stderr=subprocess.STDOUT, pass_fds=(turns[index].slot.fileno(),)
                            )
                            continue
                        except OSError as exc:
                            status = f'launch error: {exc}'
                if index in turns:
                    turns.pop(index).close()
                results.append(dict(track=index, argv=job['argv'], status=status, code=code))
                if len(jobs) == 1:
                    del pending[index]
                else:
                    pending[index] = start, jobs[1:]
            if running or (pending and not cancelled() and time.time() < last):
                time.sleep(0.1)
    finally:
        for proc in running.values():
            kill(proc)
        for turn in turns.values():
            turn.close()
    # A slow results pipe must not delay stopping a running group.
    for record in results:
        print(json.dumps(record), file=sys.stderr)
    return int(any(record['code'] != 0 for record in results))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan', type=Path)
    parser.add_argument('queue', type=Path)
    args = parser.parse_args()
    signals = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda number, frame: signals.append(number))
    try:
        schedule = parse(json.loads(args.plan.read_text()))
        return run(args.queue, schedule, lambda: bool(signals))
    except (KeyError, TypeError, ValueError, OSError, OverflowError) as exc:
        parser.error(f'check plan and local queue: {exc}')


if __name__ == '__main__':
    sys.exit(main())
