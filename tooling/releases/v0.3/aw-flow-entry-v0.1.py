#!/usr/bin/python3
"""Trusted command router. Does not implement workflow state transitions."""
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path

FLOW = Path.home() / '.agentworkflow/poc/flow'
VERSIONS = {
    '957f24488239916a9e3af9b8c0dad0c9a94982f53536e7241bef87916744497c': 'aw-flow.py',
    '83c32e9a0c61191569eface4998ac24d48333c32645616204cd22fa80e96bc38': 'aw-flow-v0.2.py',
    '9dd251ad4c3645aaaee99572bdca07be9a45d9b26acd16887a36dd22984d85d4': 'aw-flow-v0.3.py',
}
CURRENT = '9dd251ad4c3645aaaee99572bdca07be9a45d9b26acd16887a36dd22984d85d4'
OBSERVER = 'f6e3a766f79cf1295e174465806cae87c1c1a60ab2e8b22aa60bf277beecb59c'


def read(path):
    if path.resolve(strict=True) != path:
        raise ValueError('Unsafe path: ' + str(path))
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        s = os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_size > 2**20:
            raise ValueError('Unsafe file: ' + str(path))
        return f.read(2**20 + 1)


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate metadata key')
        result[key] = value
    return result


def route(args, flow=FLOW):
    if not args or args[0] in ('-h', '--help'):
        return None
    action = args[0]
    if action in ('start', 'list', 'self-test', 'integration-self-test'):
        return flow / VERSIONS[CURRENT], CURRENT
    if action not in ('status', 'reject', 'recover-format', 'approve', 'watch', 'diagnose'):
        raise ValueError('Unknown public command')
    if len(args) < 2 or not re.fullmatch('[0-9a-f]{12}', args[1]):
        raise ValueError('Expected run ID')
    meta = json.loads(read(flow / 'runs' / args[1] / 'run.json'), object_pairs_hook=unique)
    digest = meta['cliSha256']
    if digest not in VERSIONS:
        raise ValueError('Unsupported run CLI version')
    if action == 'recover-format' and digest != CURRENT:
        raise ValueError('Legacy recovery is not available through this entry point')
    if action in ('approve', 'watch', 'diagnose'):
        return flow / 'aw-flow-live-v0.3.py', OBSERVER
    return flow / VERSIONS[digest], digest


def main():
    args = sys.argv[1:]
    chosen = route(args)
    if chosen is None:
        print('AgentWorkflow v0.3\nCommands: start, list, status, approve, reject, watch, diagnose, recover-format, self-test, integration-self-test\nUse start --help for task inputs. Approval without --sha256 requires a terminal.')
        return
    path, digest = chosen
    if hashlib.sha256(read(path)).hexdigest() != digest:
        raise ValueError('Installed CLI digest mismatch')
    os.execv('/usr/bin/python3', ['/usr/bin/python3', str(path), *args])


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print('aw-flow: ' + str(exc), file=sys.stderr)
        sys.exit(1)
