"""Local Pi / Claude Code token counts and an independent plan-usage projection."""
import argparse
import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


PI = ('input', 'output', 'cacheRead', 'cacheWrite')
CLAUDE = ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens')


def instant(value):
    if type(value) in (int, float):
        return datetime.fromtimestamp(value / 1000, timezone.utc)
    if not isinstance(value, str):
        raise ValueError('expected an ISO timestamp')
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('include the time zone')
    return result


def logs(path):
    if not path.is_dir():
        yield path
        return

    def fail(error):
        raise error

    for directory, _, names in os.walk(path, onerror=fail):
        for name in names:
            if name.endswith('.jsonl'):
                yield Path(directory) / name


def summarize(paths, since):
    # Keep the last usage snapshot for each identified response, not each chunk.
    seen = {}
    skipped = 0
    files = set()
    for group, path in paths:
        for file in logs(path):
            file = file.resolve()
            if file in files or file.is_dir():
                continue
            files.add(file)
            with file.open(encoding='utf-8', errors='replace') as stream:
                for line_no, line in enumerate(stream):
                    try:
                        entry = json.loads(line)
                        msg = entry.get('message') or {}
                        native = entry.get('type') == 'assistant'
                        if not native and msg.get('role') != 'assistant':
                            continue
                        usage = msg.get('usage')
                        if not usage:
                            continue
                        keys = CLAUDE if native else PI
                        if not isinstance(usage, dict) or not any(k in usage for k in keys):
                            raise ValueError
                        counts = tuple(usage.get(k, 0) for k in keys)
                        if not all(type(v) is int and v >= 0 for v in counts):
                            raise ValueError
                        stamp = instant(entry.get('timestamp'))
                        if since and stamp < since:
                            continue
                        identity = msg.get('id') if native else entry.get('id')
                        key = (file, identity or line_no)
                        seen[key] = (group, counts)
                    except (ValueError, AttributeError, TypeError, OverflowError, OSError, RecursionError):
                        skipped += 1
    totals = {}
    for group, counts in seen.values():
        row = totals.setdefault(group, Counter())
        row.update(dict(zip(PI, counts)))
        row['calls'] += 1
    return totals, skipped


def pace(first, used, hours, remaining):
    if not (0 <= first <= used <= 100 and 0 < hours < float('inf') and 0 < remaining < float('inf')):
        raise ValueError('use rising percentages from one window and positive hours')
    rate = (used - first) / hours
    return rate, (100 - used) / remaining, used + rate * remaining


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', nargs='*', type=Path, help='JSONL file or directory per anonymous group')
    parser.add_argument('--since', type=instant, help='ISO timestamp with offset')
    parser.add_argument('--pace', nargs=4, type=float, metavar=('START_USED', 'END_USED', 'HOURS_ELAPSED', 'HOURS_LEFT'))
    args = parser.parse_args()
    if not args.paths and not args.pace:
        parser.error('supply session paths or --pace')
    if args.paths:
        rows, skipped = summarize(enumerate(args.paths, 1), args.since)
        print('group calls', *PI)
        total = Counter()
        for group in range(1, len(args.paths) + 1):
            row = rows.get(group, Counter())
            total.update(row)
            print(group, row['calls'], *(row[k] for k in PI))
        print('total', total['calls'], *(total[k] for k in PI))
        print('malformed or unsupported rows:', skipped)
    if args.pace:
        try:
            rate, target, projected = pace(*args.pace)
        except ValueError as error:
            parser.error(str(error))
        print(f'Observed {rate:.2f} points/hour; remaining budget {target:.2f} points/hour.')
        print(f'At that pace, demand by reset: {projected:.1f}% of the limit (estimate).')


if __name__ == '__main__':
    main()
