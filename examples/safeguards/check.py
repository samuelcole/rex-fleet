"""Read-only examples: compare tested merges or flag repeated failures."""
import argparse
import os
import re
import subprocess
import sys


def commit(oid):
    if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', oid):
        raise ValueError('supply full commit IDs')
    result = subprocess.run(
        ['git', '--no-replace-objects', 'show', '-s', '--format=%H %T %P', oid],
        env=dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL=''),
        capture_output=True, text=True, timeout=15, check=True,
    )
    actual, tree, *parents = result.stdout.strip().split()
    if actual != oid:
        raise ValueError('expected a commit')
    return tree, parents


def verify(tested, base, approved, live_base, live_head, landed=None):
    if (base, approved) != (live_base, live_head):
        raise ValueError('base or head moved')
    tree, parents = commit(tested)
    if parents != [base, approved]:
        raise ValueError('test a merge of the approved head into the expected base')
    if landed is not None and commit(landed) != (tree, [base]):
        raise ValueError('squash parent or tree differs from the tested merge')
    return tree


def repeated(stream):
    # One trusted local snapshot per line, not arbitrary worker messages.
    previous = set()
    for line in stream:
        current = set(line.split())
        if current & previous:
            return True
        previous = current
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='mode', required=True)
    commands.add_parser('watch')
    merge = commands.add_parser('verify')
    for field in ('tested', 'base', 'approved', 'live_base', 'live_head'):
        merge.add_argument(field)
    merge.add_argument('--landed')
    args = vars(parser.parse_args())
    if args.pop('mode') == 'watch':
        if repeated(sys.stdin):
            sys.exit('Repeated failure: inspect the local monitor.')
        return
    try:
        print('Tested tree:', verify(**args))
    except (ValueError, subprocess.SubprocessError, OSError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
