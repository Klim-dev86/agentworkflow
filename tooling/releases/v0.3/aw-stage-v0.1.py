#!/usr/bin/env python3
"""Trusted stage promotion and RED/GREEN contract, v0.1. No agent launch.
Caller must hold exclusive task ownership and stop agents/servers before use.
"""
import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from types import ModuleType

HOME = Path.home()
SDD_SHA = '88a65804789f64ebc13cc295ad67032bc03f4a8cb02f3d84459d3c9815096b41'
TDD_SHA = 'a4301110cdab15b4f05d00597aa051229261bb1e99f71a415ea5f0caa4c0b6df'
MAX = 256 * 1024


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def regular(path, limit=MAX):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        s = os.fstat(f.fileno())
        require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and not s.st_mode & 0o111 and s.st_size <= limit, f'Unsafe file: {path}')
        data = f.read(limit + 1)
    require(len(data) <= limit, 'File too large')
    return data


def module(path, expected):
    require(path.resolve(strict=True) == path, 'Unsafe adapter path')
    data = path.read_bytes()
    require(sha(data) == expected, 'Unreviewed adapter version')
    mod = ModuleType(path.stem)
    mod.__file__ = str(path)
    exec(compile(data, str(path), 'exec'), mod.__dict__)
    return mod


def load_modules():
    return (module(HOME / '.agentworkflow/poc/sdd/aw-sdd-v0.2.py', SDD_SHA),
            module(HOME / '.agentworkflow/poc/tdd/aw-tdd.py', TDD_SHA))


def put(path, obj):
    with path.open('xb') as f:
        f.write((json.dumps(obj, sort_keys=True, indent=2) + '\n').encode())


def receipt(path):
    return json.loads(regular(path, 4 * MAX))


def text_file(path):
    data = regular(path)
    require(b'\0' not in data and bool(data.decode('utf-8').strip()), f'Empty or binary draft: {path}')
    return data


class Stage:
    def __init__(self, sdd, tdd, repo, work, run):
        self.sdd, self.tdd, self.repo, self.run = sdd, tdd, repo, run
        self.valid, self.files, self.manifest = sdd.load_approved(repo, run)
        require(work.is_absolute() and work.resolve(strict=True) == work, 'Use canonical worktree')
        self.work, branch = sdd.check_worktree(repo, work, self.valid['baseCommit'])
        self.binding = dict(worktree=str(work), branch=branch, taskId=self.valid['taskId'], packageSha256=self.valid['packageSha256'], baseCommit=self.valid['baseCommit'])
        self.tests = set(self.manifest['testFiles'])
        self.impl = set(self.manifest['implementationFiles'])
        self.active = 'changes/active/' + self.valid['taskId']
        self.active_paths = {self.active + '/' + n for n in self.files}
        self.directory = work / '.aw-stage'
        self.state = run / 'stage-state'
        self.state.mkdir(mode=0o700, exist_ok=True)
        require(self.state.resolve() == self.state, 'Unsafe state path')
        require(not (run / 'sync-started.json').exists(), 'SDD sync already started')
        require(not (run / 'acceptance.json').exists(), 'Implementation already accepted')

    def path(self, name):
        return self.sdd.safe_path(self.work, name)

    def hashes(self, names):
        result = {}
        for name in sorted(names):
            path = self.path(name)
            result[name] = sha(regular(path)) if path.exists() else None
        return result

    def scope(self, staging=False):
        require(self.sdd.read_package(self.path(self.active)) == self.files, 'Active package changed')
        changes = self.sdd.changed_paths(self.work)
        if staging:
            changes = {n for n in changes if not n.startswith('.aw-stage/')}
        require(self.active_paths <= changes <= self.active_paths | self.impl | self.tests, 'Unexpected changed paths')
        # Declared files must not be hidden by ignore rules or index flags.
        for name, value in self.hashes(self.impl | self.tests).items():
            if value is not None and name not in changes:
                before = self.sdd.git(self.work, 'ls-tree', '-z', self.valid['baseCommit'], '--', name)
                require(before.startswith(b'100644 blob ') and sha(self.sdd.git(self.work, 'show', self.valid['baseCommit'] + ':' + name)) == value, 'Unreported source change: ' + name)
        return self.hashes(self.impl | self.tests)

    def no_stage(self):
        require(not self.directory.exists() and not self.directory.is_symlink(), 'Staging directory still exists')
        require(not (self.state / 'pending.json').exists(), 'Pending stage requires recovery')

    def frozen(self):
        r = receipt(self.state / 'red.json')
        require(r['binding'] == self.binding, 'RED binding mismatch')
        require(r['testHashes'] == self.hashes(self.tests), 'Frozen tests changed')
        require(r['evidenceHashes'] == self.evidence_hashes(Path(r['evidence'])), 'RED evidence changed')
        return r

    def prepare(self, stage):
        self.no_stage()
        before = self.scope()
        if stage == 'tests':
            require(not (self.state / 'tests-promoted.json').exists() and not (self.state / 'red.json').exists(), 'Tests already promoted/frozen')
            require(all(before[n] is not None for n in self.impl), 'Trusted contract/stubs missing')
            for n in self.tests:
                entry = self.sdd.git(self.work, 'ls-tree', '-z', self.valid['baseCommit'], '--', n)
                expected = sha(self.sdd.git(self.work, 'show', self.valid['baseCommit'] + ':' + n)) if entry else None
                require(before[n] == expected, 'Tests changed before writing stage: ' + n)
            names = self.tests
        else:
            frozen = self.frozen()
            require(not (self.state / 'green.json').exists(), 'GREEN already verified')
            attempts = sorted(self.state.glob('implementation-*.json'))
            require(len(attempts) < self.manifest['limits']['implementationAttempts'], 'Implementation attempt budget exhausted')
            expected = receipt(attempts[-1])['hashes'] if attempts else {**frozen['testHashes'], **frozen['implementationHashes']}
            require(before == expected, 'Implementation changed outside promoted stage')
            names = self.impl
        # All files in the manifest must be supplied as complete postimages.
        put(self.state / 'pending.json', dict(binding=self.binding, stage=stage, before=before))
        self.directory.mkdir(mode=0o700)
        draft = self.directory / stage
        draft.mkdir(mode=0o700)
        for n in sorted(names):
            target = draft / n
            target.parent.mkdir(parents=True, exist_ok=True)
            if before[n] is not None:
                target.write_bytes(regular(self.path(n)))
        return dict(status='prepared', stage=stage, writableDirectory=str(draft), paths=sorted(names))

    def drafts(self, stage, names):
        require(self.directory.resolve(strict=True) == self.directory and set(p.name for p in self.directory.iterdir()) == {stage}, 'Unexpected staging root')
        root = self.directory / stage
        require(root.is_dir() and not root.is_symlink(), 'Unsafe draft root')
        dirs = {str(p) for n in names for p in Path(n).parents if str(p) != '.'}
        found = {}
        for parent, subdirs, files in os.walk(root, followlinks=False):
            for name in subdirs:
                p = Path(parent) / name
                require(not p.is_symlink() and p.relative_to(root).as_posix() in dirs, 'Unexpected draft directory')
            for name in files:
                p = Path(parent) / name
                n = p.relative_to(root).as_posix()
                require(n in names, 'Unexpected draft file: ' + n)
                found[n] = text_file(p)
        require(set(found) == names, 'Missing approved draft files')
        return found

    def promote(self, stage):
        pending = receipt(self.state / 'pending.json')
        require(pending['binding'] == self.binding and pending['stage'] == stage, 'Stage binding mismatch')
        require(self.scope(staging=True) == pending['before'], 'Project files changed during agent turn')
        if stage == 'implementation':
            self.frozen()
        names = self.tests if stage == 'tests' else self.impl
        files = self.drafts(stage, names)
        require(any(sha(data) != pending['before'][n] for n, data in files.items()), 'Drafts make no changes')
        # No writes to project before all drafts have been validated.
        # A partial promotion leaves pending.json and must be recovered manually.
        for n, data in sorted(files.items()):
            target = self.path(n)
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix='.aw-promote-', dir=target.parent)
            try:
                with os.fdopen(fd, 'wb') as f:
                    f.write(data)
                os.chmod(tmp, 0o644)
                os.replace(tmp, target)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
        shutil.rmtree(self.directory)
        after = self.scope()
        require(all(after[n] == (sha(files[n]) if n in names else pending['before'][n]) for n in after), 'Promotion integrity failure')
        if stage == 'tests':
            put(self.state / 'tests-promoted.json', dict(binding=self.binding, hashes=after))
        else:
            self.frozen()
            attempt = len(list(self.state.glob('implementation-*.json'))) + 1
            put(self.state / f'implementation-{attempt:02}.json', dict(binding=self.binding, hashes=after))
        (self.state / 'pending.json').unlink()
        return dict(status='promoted', stage=stage, hashes={n: after[n] for n in sorted(names)})

    def evidence_hashes(self, directory):
        require(directory.is_absolute() and directory.resolve(strict=True) == directory, 'Unsafe evidence directory')
        self.sdd.protected_location(self.repo, directory)
        return {n: sha(regular(directory / n, 16 * MAX)) for n in ('report.json', 'guard.json', 'verdict.json', 'command.json')}

    def gate(self, phase):
        self.no_stage()
        before = self.scope()
        if phase == 'red':
            require(not (self.state / 'red.json').exists(), 'RED already frozen')
            require(receipt(self.state / 'tests-promoted.json') == dict(binding=self.binding, hashes=before), 'Promoted tests or contract changed')
        else:
            frozen = self.frozen()
            require(not (self.state / 'green.json').exists(), 'GREEN already verified')
            attempts = sorted(self.state.glob('implementation-*.json'))
            require(bool(attempts), 'No promoted implementation')
            require(receipt(attempts[-1]) == dict(binding=self.binding, hashes=before), 'Implementation differs from promoted stage')
        result = self.tdd.run_gate(phase, self.work, sorted(self.tests))
        require(self.scope() == before, 'Source or tests changed during verification')
        if not result['passed']:
            return result
        directory = Path(result['evidence'])
        require(receipt(directory / 'verdict.json') == result, 'Gate evidence mismatch')
        hashes = self.evidence_hashes(directory)
        ids = sorted((i['file'], i['name']) for i in result['testIds'])
        require(bool(ids) and len(ids) == len(set(ids)) and {i[0] for i in ids} == self.tests, 'Invalid test identities')
        if phase == 'green':
            require([list(i) for i in ids] == frozen['testIds'], 'RED/GREEN test identities differ')
            require(any(before[n] != frozen['implementationHashes'][n] for n in self.impl), 'No implementation change since RED')
            self.frozen()
        put(self.state / (phase + '.json'), dict(binding=self.binding, testHashes=self.hashes(self.tests), implementationHashes=self.hashes(self.impl), testIds=ids, evidence=str(directory), evidenceHashes=hashes))
        return result


def self_test():
    # Real SDD validation and Git worktrees; fake gate only for lifecycle tests.
    here = Path(__file__).resolve().parent
    sdd_path = here / 'aw-sdd-v0.2.py'
    if not sdd_path.exists():
        sdd_path = HOME / '.agentworkflow/poc/sdd/aw-sdd-v0.2.py'
    sdd = module(sdd_path, SDD_SHA)
    with tempfile.TemporaryDirectory(prefix='aw-stage-test-') as tmp:
        root = Path(tmp).resolve(); repo = root / 'main'; repo.mkdir()
        sdd.git(repo, 'init', '-q', '--initial-branch=main', '--template=')
        (repo / 'src').mkdir(); (repo / 'src/old.ts').write_text('export const old = 1\n')
        sdd.git(repo, 'add', '.'); sdd.git(repo, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'base')
        base = sdd.git(repo, 'rev-parse', 'HEAD').decode().strip()
        pkg = root / 'package'; pkg.mkdir()
        m = dict(schemaVersion=1, taskId='999-fixture', baseCommit=base, specFiles=['specs/new.md'], implementationFiles=['src/new.ts'], testFiles=['src/new.test.ts'], agent=dict(model='gpt-6.2-sol', reasoningEffort='low'), limits=dict(implementationAttempts=2, agentTimeoutSeconds=300))
        for n in ('proposal.md','plan.md','acceptance.md'): (pkg/n).write_text('# Fixture\n')
        put(pkg/'manifest.json', m)
        (pkg/'spec.patch').write_text('diff --git a/specs/new.md b/specs/new.md\nnew file mode 100644\n--- /dev/null\n+++ b/specs/new.md\n@@ -0,0 +1 @@\n+# New\n')
        work = root/'feature'; sdd.git(repo,'worktree','add','-qb','feature',str(work))
        run=root/'run'; sdd.approve(repo,pkg,run,sdd.validate(repo,pkg)['packageSha256'])
        active=work/'changes/active/999-fixture'; shutil.copytree(pkg,active)
        stub=work/'src/new.ts'; stub.write_text('export const value = 0\n')
        class Fake:
            different=False
            fail=False
            def run_gate(self,phase,work,tests):
                d=Path(tempfile.mkdtemp(dir=root)); result=dict(passed=not self.fail, status='TEST_FAILURE' if self.fail else ('EXPECTED_FAILURE' if phase=='red' else 'PASSED'), evidence=str(d), testIds=[dict(file=tests[0],name='other' if self.different else 'contract')])
                for n in ('report.json','guard.json','command.json'): put(d/n,{})
                put(d/'verdict.json',result); return result
        fake=Fake(); a=Stage(sdd,fake,repo,work,run); count=0
        def reject(label,fn):
            nonlocal count
            try: fn()
            except (ValueError,OSError): print('PASS: rejected '+label); count+=1
            else: raise AssertionError(label)
        reject('implementation before RED',lambda:a.prepare('implementation'))
        draft=Path(a.prepare('tests')['writableDirectory'])/'src/new.test.ts'
        reject('missing draft',lambda:a.promote('tests'))
        draft.write_text('// test fixture\n')
        extra=draft.parent/'extra.ts'; extra.write_text('extra'); reject('extra draft',lambda:a.promote('tests')); extra.unlink()
        draft.unlink(); draft.symlink_to(stub); reject('symlink draft',lambda:a.promote('tests')); draft.unlink()
        os.link(stub,draft); reject('hardlink draft',lambda:a.promote('tests')); draft.unlink()
        os.mkfifo(draft); reject('FIFO draft',lambda:a.promote('tests')); draft.unlink()
        draft.write_text('// test fixture\n'); draft.chmod(0o700); reject('executable draft',lambda:a.promote('tests')); draft.chmod(0o600)
        original=stub.read_bytes(); stub.write_text('unexpected'); reject('contract changed during stage',lambda:a.promote('tests')); stub.write_bytes(original)
        a.promote('tests'); print('PASS: test promotion'); count+=1
        a.gate('red'); print('PASS: RED frozen'); count+=1
        test=work/'src/new.test.ts'; old=test.read_bytes(); test.write_text('changed'); reject('frozen test changed',lambda:a.prepare('implementation')); test.write_bytes(old)
        reject('repeat test stage',lambda:a.prepare('tests'))
        evidence=Path(receipt(a.state/'red.json')['evidence'])/'report.json'; saved=evidence.read_bytes(); evidence.write_text('{} changed'); reject('RED evidence changed',lambda:a.prepare('implementation')); evidence.write_bytes(saved)
        draft=Path(a.prepare('implementation')['writableDirectory'])/'src/new.ts'; reject('unchanged implementation',lambda:a.promote('implementation')); draft.write_text('export const value = 1\n'); a.promote('implementation'); print('PASS: implementation promotion'); count+=1
        accepted=stub.read_bytes(); stub.write_text('export const value = 99\n'); reject('implementation changed outside promotion',lambda:a.gate('green')); stub.write_bytes(accepted)
        fake.fail=True; require(not a.gate('green')['passed'] and not (a.state/'green.json').exists(), 'Failed GREEN advanced'); print('PASS: failed GREEN not accepted'); count+=1; fake.fail=False
        draft=Path(a.prepare('implementation')['writableDirectory'])/'src/new.ts'; draft.write_text('export const value = 2\n'); a.promote('implementation'); reject('attempt budget exhausted',lambda:a.prepare('implementation'))
        fake.different=True; reject('different GREEN identities',lambda:a.gate('green')); fake.different=False
        a.gate('green'); print('PASS: GREEN verified'); count+=1
        reject('stage after GREEN',lambda:a.prepare('implementation'))
        require(not sdd.git(repo,'status','--porcelain'), 'Main mutated'); print('PASS: main unchanged'); count+=1
        print(f'STAGE ADAPTER SELF-TEST PASSED ({count}/{count})')


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('self-test')
    for cmd in ('prepare','promote','gate'):
        q=sub.add_parser(cmd)
        for name in ('repo','worktree','run'): q.add_argument('--'+name, type=Path,required=True)
        if cmd=='gate': q.add_argument('--phase',choices=['red','green'],required=True)
        else: q.add_argument('--stage',choices=['tests','implementation'],required=True)
    a=p.parse_args()
    try:
        if a.command=='self-test': self_test(); return 0
        sdd,tdd=load_modules(); stage=Stage(sdd,tdd,a.repo,a.worktree,a.run)
        result=stage.gate(a.phase) if a.command=='gate' else getattr(stage,a.command)(a.stage)
        print(json.dumps(result,indent=2)); return 0 if result.get('passed',True) else 1
    except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError) as e:
        print(json.dumps(dict(status='blocked',passed=False,reason=str(e)[:1000]))); return 1


if __name__=='__main__':
    raise SystemExit(main())
