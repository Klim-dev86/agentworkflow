#!/usr/bin/env python3
"""Trusted development step adapter v0.1; Spec Kit owns sequencing and approvals.
Requires a protected development-ready.json from trusted preparation, an approved
SDD run and exclusive task ownership. Does not provision, approve or integrate.
Exit 0 = passed, 10 = retryable GREEN (budget remains), 1 = blocked.
"""
import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from types import ModuleType

HOME = Path.home()
AW = HOME / '.agentworkflow'
ROOT = HOME / 'projects/agentworkflow'
BASE = '98c69abbd4c7ba75335b3eebd1c999343423a74c'
AGENT_SHA = 'e98798c1a31d425e15e82dc8427185bd530f6b42b96bd63749ecabb8ae2e9843'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_agent(path):
    require(path.resolve(strict=True) == path, 'Unsafe agent adapter path')
    data = path.read_bytes()
    require(sha(data) == AGENT_SHA, 'Unreviewed agent adapter')
    mod = ModuleType('aw_agent'); mod.__file__ = str(path)
    exec(compile(data, str(path), 'exec'), mod.__dict__)
    return mod


def modules(test=False):
    here = Path(__file__).resolve().parent
    local = here / 'aw-agent-v0.2.py'
    agent = load_agent(local if test and local.is_file() else AW / 'poc/agent/aw-agent-v0.2.py')
    local = here / 'aw-stage-v0.1.py'
    stage = agent.load_stage(local if test and local.is_file() else None)
    local = here / 'aw-sdd-v0.2.py'
    if test and local.is_file():
        sdd = stage.module(local, stage.SDD_SHA)
        tdd = stage.module(here / 'aw-tdd-v0.1.py', stage.TDD_SHA)
    else:
        sdd, tdd = stage.load_modules()
    return agent, stage, sdd, tdd


def ids(result):
    values = result['testIds']
    require(isinstance(values, list), 'Missing test identities')
    pairs = sorted((i['file'], i['name']) for i in values)
    require(bool(pairs) and len(pairs) == len(set(pairs)), 'Invalid test identities')
    return [list(i) for i in pairs]


def baseline_ok(report):
    require(report.get('schemaVersion') == 1 and report.get('status') == 'passed' and report.get('failedStage') is None, 'Baseline not passed')
    stages = report['stages']
    require([s['name'] for s in stages] == ['typecheck', 'lint', 'format:check', 'test'] and all(s['status'] == 'passed' and s['exitCode'] == 0 for s in stages), 'Incomplete baseline')


def receipt(mod, path):
    return json.loads(mod.regular(path, 4 * mod.MAX), object_pairs_hook=unique)


def unique(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, 'Duplicate JSON key')
        out[key] = value
    return out


def probe(agent, stage, name, directory):
    """Check the generated directory profile via direct sandbox, not an LLM.
    This does not prove that exec applies the same effective policy.
    """
    draft = stage.directory / name
    protected = stage.path(sorted(stage.impl if name == 'tests' else stage.tests)[0])
    common = Path(stage.sdd.git(stage.work, 'rev-parse', '--path-format=absolute', '--git-common-dir').decode().strip()).resolve(strict=True)
    env = agent.client_env(); agent.runtime_check(env)
    launch = agent.command(stage.work, common, draft)
    config = [launch[i+1] for i, x in enumerate(launch) if x == '-c']
    before = stage.scope(staging=True)
    code = '''import errno, json, os, sys
from pathlib import Path
root, protected = map(Path, sys.argv[1:])
canary = root / '.aw-flow-write-probe'
with canary.open('xb') as f:
    f.write(b'probe')
assert canary.read_bytes() == b'probe'
canary.unlink()
try:
    with protected.open('r+b'):
        pass
except OSError as exc:
    assert exc.errno in (errno.EROFS, errno.EPERM, errno.EACCES)
    print(json.dumps({'draftWritable': True, 'protectedWriteDenied': True, 'errno': errno.errorcode[exc.errno]}))
else:
    raise SystemExit('Unexpected protected write access')
'''
    cmd = [launch[0], 'sandbox', *[a for c in config for a in ('-c', c)], '--permission-profile', 'aw_stage', '--cd', str(stage.work), '--', '/usr/bin/python3', '-c', code, str(draft), str(protected)]
    (directory / 'probe-command.json').write_text(json.dumps(cmd, indent=2)+'\n')
    p = subprocess.run(cmd, cwd=stage.work, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    (directory / 'probe.stdout').write_bytes(p.stdout); (directory / 'probe.stderr').write_bytes(p.stderr)
    require(p.returncode == 0, 'Stage permission probe failed; inspect evidence')
    result = json.loads(p.stdout, object_pairs_hook=unique)
    require(result.get('draftWritable') is True and result.get('protectedWriteDenied') is True and result.get('errno') in ('EROFS','EACCES','EPERM'), 'Unexpected probe result')
    require(stage.scope(staging=True) == before and not (draft / '.aw-flow-write-probe').exists(), 'Probe changed artifacts')
    return result


class Development:
    def __init__(self, agent, mod, stage, probe_fn=probe, agent_fn=None):
        self.agent, self.mod, self.stage = agent, mod, stage
        self.probe_fn = probe_fn
        self.agent_fn = agent_fn or agent.run_agent
        self.root = stage.run / 'development-steps'
        self.root.mkdir(mode=0o700, exist_ok=True)
        require(self.root.resolve(strict=True) == self.root, 'Unsafe step state')
        self.ready = receipt(mod, stage.run / 'development-ready.json')
        require(set(self.ready) == {'schemaVersion','binding','seedHashes','baselineSha256'} and self.ready['schemaVersion'] == 1 and self.ready['binding'] == stage.binding, 'Preparation binding mismatch')
        baseline = mod.regular(stage.run / 'baseline.json', 4 * mod.MAX)
        require(sha(baseline) == self.ready['baselineSha256'], 'Baseline evidence changed')
        baseline_ok(json.loads(baseline, object_pairs_hook=unique))
        require(set(self.ready['seedHashes']) == stage.impl | stage.tests, 'Preparation scope mismatch')

    def get(self, label):
        folder = self.root / label
        require(folder.resolve(strict=True) == folder, 'Unsafe previous step directory')
        value = receipt(self.mod, folder / 'outcome.json')
        require(value['binding'] == self.stage.binding and value['step'] == label, 'Step receipt binding mismatch')
        return value

    def validate_gate(self, result, phase):
        s = self.stage
        require(result.get('phase') == phase and result.get('schemaVersion') == 1, 'Wrong gate result')
        directory = Path(result['evidence'])
        hashes = s.evidence_hashes(directory)
        require(receipt(self.mod, directory / 'verdict.json') == result, 'Gate evidence differs from verdict')
        result_ids = ids(result)
        require({i[0] for i in result_ids} == s.tests, 'Gate test scope mismatch')
        if phase == 'green':
            require(result_ids == s.frozen()['testIds'], 'GREEN identities differ from RED')
        return hashes

    def previous_retry(self, attempt):
        require(attempt == 2, 'Unsupported retry attempt')
        previous = self.get('implementation-01')
        require(previous['status'] == 'retryable' and previous['exitCode'] == 10, 'Previous GREEN did not authorize a retry')
        require(previous['afterHashes'] == self.stage.scope(), 'Implementation changed since failed GREEN')
        result = previous['gate']
        require(result['status'] == 'TEST_FAILURE' and result['passed'] is False, 'Not a retryable assertion failure')
        require(self.validate_gate(result, 'green') == previous['gateEvidenceHashes'], 'Failed GREEN evidence changed')
        # Bounded failure data from the exact previous verdict; never instructions.
        rows = result['failures']
        require(isinstance(rows, list) and bool(rows), 'Missing failure diagnostics')
        feedback = json.dumps({'status': 'TEST_FAILURE', 'failures': rows}, ensure_ascii=False)
        require(0 < len(feedback.encode()) <= 8192, 'Retry diagnostics exceed budget; human review required')
        return feedback

    def step(self, action):
        s = self.stage
        # No replay even after failure/interruption. Recovery is an explicit future operation.
        s.no_stage()
        if action == 'test-red':
            name, phase, label = 'tests', 'red', 'test-red'
            require(s.scope() == self.ready['seedHashes'], 'Prepared inputs changed')
            feedback = None
        else:
            require(action == 'implementation-green', 'Unknown step')
            name, phase = 'implementation', 'green'
            red = self.get('test-red')
            require(red['status'] == 'passed' and red['gate']['status'] == 'EXPECTED_FAILURE', 'Missing accepted RED step')
            frozen = s.frozen()
            require(red['gateEvidenceHashes'] == frozen['evidenceHashes'] and red['afterHashes'] == {**frozen['testHashes'], **frozen['implementationHashes']}, 'RED receipt mismatch')
            attempts = sorted(s.state.glob('implementation-*.json'))
            attempt = len(attempts) + 1
            require(attempt <= s.manifest['limits']['implementationAttempts'], 'Implementation attempt budget exhausted')
            label = f'implementation-{attempt:02}'
            require(not (s.state / 'green.json').exists(), 'GREEN already verified')
            if attempt == 1:
                require(s.scope() == red['afterHashes'], 'Source changed after RED')
                feedback = None
            else:
                feedback = self.previous_retry(attempt)
        folder = self.root / label
        folder.mkdir(mode=0o700)  # Existing directory (including partial run) blocks replay.
        self.mod.put(folder / 'started.json', {'binding':s.binding,'step':label,'beforeHashes':s.scope()})
        out = {'schemaVersion':1,'binding':s.binding,'step':label,'status':'blocked','exitCode':1}
        try:
            out['prepare'] = s.prepare(name)
            out['probe'] = self.probe_fn(self.agent, s, name, folder)
            generated = self.agent_fn(s, name, self.mod, feedback)
            out['agent'] = generated
            require(generated.get('passed') is True and generated.get('status') == 'draft-ready' and generated.get('stage') == name, 'Agent did not produce drafts')
            drafts = s.drafts(name, s.tests if name == 'tests' else s.impl)
            require({n:sha(data) for n,data in drafts.items()} == generated['draftHashes'], 'Draft hashes differ from agent receipt')
            out['promotion'] = s.promote(name)
            require(out['promotion']['hashes'] == generated['draftHashes'], 'Promotion hashes mismatch')
            result = s.gate(phase); out['gate'] = result
            out['afterHashes'] = s.scope()
            if result.get('passed') is True:
                require(result['status'] == ('EXPECTED_FAILURE' if phase == 'red' else 'PASSED'), 'Unexpected passing status')
                out['gateEvidenceHashes'] = self.validate_gate(result, phase)
                out.update(status='passed',exitCode=0)
            elif phase == 'green' and result.get('status') == 'TEST_FAILURE':
                out['gateEvidenceHashes'] = self.validate_gate(result, phase)
                if attempt < s.manifest['limits']['implementationAttempts']:
                    out.update(status='retryable',exitCode=10)
                else:
                    out['reason'] = 'Implementation attempt budget exhausted'
            else:
                out['reason'] = 'Gate blocked: '+str(result.get('status'))
        except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError) as exc:
            out.update(status='blocked',exitCode=1,reason=str(exc)[:1000])
        self.mod.put(folder / 'outcome.json', out)
        return out

    def check_green(self):
        s = self.stage
        s.no_stage(); frozen = s.frozen()
        green = receipt(self.mod,s.state/'green.json')
        require(green['binding']==s.binding and green['testIds']==frozen['testIds'], 'GREEN contract mismatch')
        require(s.scope()=={**green['testHashes'],**green['implementationHashes']}, 'Verified code changed')
        attempts=sorted(s.state.glob('implementation-*.json'))
        result=self.get(f'implementation-{len(attempts):02}')
        require(result['status']=='passed' and result['gate']['status']=='PASSED' and result['afterHashes']==s.scope(), 'No accepted GREEN step')
        require(self.validate_gate(result['gate'],'green')==result['gateEvidenceHashes']==green['evidenceHashes'], 'GREEN evidence changed')
        return {'status':'green-verified','exitCode':0,'binding':s.binding,'review':s.sdd.review(s.repo,s.work,s.run),'testIds':green['testIds']}


def locked(run):
    # Cooperative per-run lock; external arbitrary writes are not prevented.
    fd=os.open(run/'development.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BaseException:
        os.close(fd); raise
    return fd


def self_test():
    import shutil
    agent,mod,sdd,_=modules(test=True)
    count=0
    def check(label, condition):
        nonlocal count
        require(condition,label); count+=1; print('PASS: '+label,flush=True)
    def reject(label,fn):
        try: fn()
        except (ValueError,OSError,KeyError): check(label,True)
        else: raise AssertionError(label)
    with tempfile.TemporaryDirectory(prefix='aw-flow-step-') as tmp:
        root=Path(tmp).resolve(); repo=root/'main'; repo.mkdir()
        sdd.git(repo,'init','-q','--initial-branch=main','--template='); (repo/'src').mkdir(); (repo/'src/old.ts').write_text('export const old = 1\n')
        sdd.git(repo,'add','.'); sdd.git(repo,'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','base')
        base=sdd.git(repo,'rev-parse','HEAD').decode().strip()
        class Gate:
            def __init__(self, scenario): self.scenario=scenario; self.calls=0
            def run_gate(self,phase,work,tests):
                self.calls+=1
                green=phase=='green'; passed=not green or self.scenario=='success' or (self.scenario=='retry' and self.calls==3)
                status=('PASSED' if green else 'EXPECTED_FAILURE') if passed else ('UNHANDLED_ERROR' if self.scenario=='infra' else 'TEST_FAILURE')
                d=Path(tempfile.mkdtemp(dir=root)); r=dict(schemaVersion=1,phase=phase,passed=passed,status=status,evidence=str(d),testIds=[dict(file=tests[0],name='changed' if green and self.scenario=='ids' else 'contract')],failures=[dict(file=tests[0],name='contract',message='AssertionError: expected 0 to be 1')])
                for n in ('report.json','guard.json','command.json'): mod.put(d/n,{})
                mod.put(d/'verdict.json',r); return r
        def fixture(scenario, limit=2):
            d=root/scenario; d.mkdir(); pkg=d/'package'; pkg.mkdir()
            for n in ('proposal.md','plan.md','acceptance.md'): (pkg/n).write_text('# Fixture\n')
            mod.put(pkg/'manifest.json',dict(schemaVersion=1,taskId='999-fixture',baseCommit=base,specFiles=['specs/new.md'],implementationFiles=['src/new.ts'],testFiles=['src/new.test.ts'],agent=dict(model='gpt-6.2-sol',reasoningEffort='low'),limits=dict(implementationAttempts=limit,agentTimeoutSeconds=180)))
            (pkg/'spec.patch').write_text('diff --git a/specs/new.md b/specs/new.md\nnew file mode 100644\n--- /dev/null\n+++ b/specs/new.md\n@@ -0,0 +1 @@\n+# New\n')
            work=d/'feature'; sdd.git(repo,'worktree','add','-qb',scenario,str(work)); run=d/'run'; sdd.approve(repo,pkg,run,sdd.validate(repo,pkg)['packageSha256'])
            shutil.copytree(pkg,work/'changes/active/999-fixture'); (work/'src/new.ts').write_text('export const value = 0\n')
            s=mod.Stage(sdd,Gate(scenario),repo,work,run)
            mod.put(run/'baseline.json',dict(schemaVersion=1,status='passed',failedStage=None,stages=[dict(name=n,status='passed',exitCode=0) for n in ('typecheck','lint','format:check','test')]))
            mod.put(run/'development-ready.json',dict(schemaVersion=1,binding=s.binding,seedHashes=s.scope(),baselineSha256=sha((run/'baseline.json').read_bytes())))
            def fake_agent(stage,name,mod,feedback):
                if scenario=='agentfail': return dict(passed=False,status='blocked')
                names=stage.tests if name=='tests' else stage.impl
                if name=='implementation' and list(stage.state.glob('implementation-*.json')):
                    require('AssertionError' in feedback,'Retry feedback missing')
                for n in names: (stage.directory/name/n).write_text('// '+name+(' fix' if feedback else '')+'\n')
                return dict(passed=True,status='draft-ready',stage=name,draftHashes={n:sha((stage.directory/name/n).read_bytes()) for n in names})
            return Development(agent,mod,s,lambda *a: {'mock':True},fake_agent)
        a=fixture('success'); reject('implementation before RED',lambda:a.step('implementation-green')); check('test RED',a.step('test-red')['exitCode']==0); reject('duplicate RED',lambda:a.step('test-red')); check('first GREEN',a.step('implementation-green')['exitCode']==0); check('verified review fingerprint',a.check_green()['status']=='green-verified'); reject('repeat GREEN',lambda:a.step('implementation-green'))
        (a.stage.work/'src/new.ts').write_text('changed'); reject('code changed after GREEN',a.check_green)
        a=fixture('retry'); a.step('test-red'); check('retryable GREEN',a.step('implementation-green')['exitCode']==10); check('second GREEN uses diagnostics',a.step('implementation-green')['exitCode']==0); check('retry verified',a.check_green()['status']=='green-verified')
        a=fixture('exhausted'); a.step('test-red'); check('first failure retryable',a.step('implementation-green')['exitCode']==10); check('budget exhausted blocks',a.step('implementation-green')['exitCode']==1); reject('third attempt denied',lambda:a.step('implementation-green'))
        a=fixture('infra'); a.step('test-red'); check('infrastructure error blocks',a.step('implementation-green')['exitCode']==1); reject('infrastructure cannot retry',lambda:a.step('implementation-green'))
        a=fixture('ids'); a.step('test-red'); check('changed failing identities block',a.step('implementation-green')['exitCode']==1); reject('different tests cannot retry',lambda:a.step('implementation-green'))
        a=fixture('tamper'); a.step('test-red'); r=a.step('implementation-green'); check('initial retry permitted',r['exitCode']==10); (Path(r['gate']['evidence'])/'report.json').write_text('tampered'); reject('tampered retry evidence',lambda:a.step('implementation-green'))
        a=fixture('agentfail'); check('agent failure blocks',a.step('test-red')['exitCode']==1); reject('agent failure not replayed',lambda:a.step('test-red'))
        a=fixture('interrupted'); (a.root/'test-red').mkdir(); reject('interrupted step not replayed',lambda:a.step('test-red'))
        a=fixture('seed'); (a.stage.work/'src/new.ts').write_text('changed'); reject('prepared seed changed',lambda:a.step('test-red'))
        a=fixture('baseline'); (a.stage.run/'baseline.json').write_text('{}'); reject('baseline evidence changed',lambda:Development(agent,mod,a.stage))
        fd=locked(a.stage.run)
        try: reject('concurrent run lock',lambda:locked(a.stage.run))
        finally: os.close(fd)
        check('main unchanged',not sdd.git(repo,'status','--porcelain'))
    print(f'FLOW STEP SELF-TEST PASSED ({count}/{count})')


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest='action',required=True); sub.add_parser('self-test')
    for name in ('test-red','implementation-green','check-green'):
        q=sub.add_parser(name); q.add_argument('--worktree',type=Path,required=True); q.add_argument('--run',type=Path,required=True)
    a=p.parse_args()
    try:
        if a.action=='self-test': self_test(); return 0
        agent,mod,sdd,tdd=modules(); repo=ROOT/'main'; work=a.worktree; run=a.run
        require(work.parent==ROOT/'worktrees' and work.resolve(strict=True)==work,'Expected canonical project worktree')
        sdd.protected_location(repo,run); require(run.is_dir(),'Missing protected run')
        require(sdd.git(repo,'rev-parse','HEAD').decode().strip()==BASE,'Unexpected workflow baseline')
        fd=locked(run)
        try:
            s=mod.Stage(sdd,tdd,repo,work,run); d=Development(agent,mod,s)
            outcome=d.check_green() if a.action=='check-green' else d.step(a.action)
        finally: os.close(fd)
        print(json.dumps(outcome,indent=2)); return outcome['exitCode']
    except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        print(json.dumps({'status':'blocked','exitCode':1,'reason':str(exc)[:1000]})); return 1

if __name__=='__main__':
    raise SystemExit(main())
