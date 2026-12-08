#!/usr/bin/env python3
"""AgentWorkflow operator CLI candidate v0.3. Spec Kit owns sequencing.
Trusted host only. No generic resume. Format-only recovery creates a new run with reviewed imported drafts.
One operator invocation at a time; stop all manual agents/servers for the task.
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from types import ModuleType

HOME = Path.home()
AW = HOME / '.agentworkflow'
ROOT = HOME / 'projects/agentworkflow'
REPO = ROOT / 'main'
FLOW = AW / 'poc/flow'
RUNS = FLOW / 'runs'
PINS = {
    'step': (FLOW/'aw-flow-step.py', 'b91baf2735fa01eb0087b4c24c1610ba1af3616c2bc3d012c9b55a346b07393c'),
    'yaml': (FLOW/'aw-development.yml', '605913cdd94c9402b9702f854968b66625d2d7a930a0b890101c9f9d89bdc7ec'),
    'manager': (AW/'bin/aw-worktree', 'e15e7787f6084d59a56556bc7e4c35fbcff12975a57630a4e8dae6b45263797e'),
    'launcher': (AW/'bin/aw-codex', '4ebe1f38a1b3fee3c81a1a0d8442adf382b9c536a3c35cb86c09ea2108d2abd0'),
}
VENV = AW/'poc/spec-kit-1.4.8/venv'
GATES = {'requirements-approval': 'requirements_verdict', 'executable-review': 'executable_verdict', 'final-acceptance': 'acceptance_verdict'}
MAX = 256 * 1024


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def unique(pairs):
    result = {}
    for key, value in pairs:
        need(key not in result, 'Duplicate JSON key')
        result[key] = value
    return result


def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False)+'\n').encode()


def regular(path, limit=MAX):
    need(path.resolve(strict=True) == path, 'Unsafe path: '+str(path))
    with os.fdopen(os.open(path, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK), 'rb') as f:
        info = os.fstat(f.fileno())
        need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= limit, 'Unsafe file: '+str(path))
        data = f.read(limit+1)
    need(len(data)<=limit, 'Oversized file')
    return data


def read(path):
    return json.loads(regular(path, 8*MAX), object_pairs_hook=unique)


def put(path, value):
    with path.open('xb') as f:
        f.write(encode(value))
        f.flush(); os.fsync(f.fileno())


def atomic(path, value):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.state-')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(encode(value)); f.flush(); os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name): os.unlink(name)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as f: f.write(data)


def pinned(name):
    path, expected = PINS[name]
    need(sha(regular(path)) == expected, 'Unreviewed '+name+' executable/definition')
    return path


def load_step():
    path = pinned('step')
    mod = ModuleType('aw_flow_step'); mod.__file__ = str(path)
    exec(compile(regular(path),str(path),'exec'),mod.__dict__)
    return mod


def locked(path):
    fd = os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BaseException: os.close(fd); raise
    return fd


def env(home=HOME):
    keep = {'USER','LOGNAME','SHELL','LANG','TERM','DBUS_SESSION_BUS_ADDRESS','XDG_RUNTIME_DIR','DISPLAY','WAYLAND_DISPLAY','XAUTHORITY'}
    e = {k:v for k,v in os.environ.items() if k in keep or k.startswith('LC_')}
    e.update(HOME=str(home),PATH='/usr/bin:/bin',GIT_TERMINAL_PROMPT='0',GIT_PAGER='cat',LANG='C.UTF-8')
    return e


def run_command(argv, cwd, folder, timeout, environment=None):
    folder.mkdir(mode=0o700)
    put(folder/'command.json',list(map(str,argv)))
    with (folder/'stdout.log').open('xb') as out, (folder/'stderr.log').open('xb') as err:
        p = subprocess.run(list(map(str,argv)),cwd=cwd,env=environment or env(),stdin=subprocess.DEVNULL,stdout=out,stderr=err,timeout=timeout)
    put(folder/'exit.json',{'exitCode':p.returncode})
    return p.returncode


def output(folder):
    return regular(folder/'stdout.log',32*1024*1024)


def good(rc, folder):
    need(rc==0, 'Command failed; inspect '+str(folder))


def tree_hashes(root):
    need(root.is_dir() and root.resolve(strict=True)==root,'Unsafe tree: '+str(root))
    result={}
    for parent,dirs,files in os.walk(root,followlinks=False):
        for n in dirs:
            p=Path(parent)/n; need(not p.is_symlink(),'Symlink directory: '+str(p))
        for n in files:
            p=Path(parent)/n; result[p.relative_to(root).as_posix()]=sha(regular(p,32*1024*1024))
    return result


def digest_obj(value): return sha(encode(value))


def evaluator_contract(value):
    """Explicit, human-reviewed flat Node test names, not inferred from output."""
    need(isinstance(value,dict) and set(value)=={'schemaVersion','testNames'} and type(value['schemaVersion']) is int and value['schemaVersion']==1,'Invalid evaluator contract')
    names=value['testNames']
    need(isinstance(names,list) and 1<=len(names)<=500,'Invalid evaluator test count')
    need(all(isinstance(n,str) and 1<=len(n)<=240 and n==n.strip() and n.isprintable() and '#' not in n and chr(92) not in n for n in names),'Invalid evaluator test name')
    need(len(set(names))==len(names),'Duplicate evaluator test name')
    return value


def strict_evaluation(tap, contract, rc):
    names=evaluator_contract(contract)['testNames']
    need(type(rc) is int and rc==0,'Evaluator exit not successful')
    lines=tap.splitlines()
    need(lines.count('TAP version 13')==1,'Missing or ambiguous TAP version')
    for key,count in {'tests':len(names),'pass':len(names),'fail':0,'cancelled':0,'skipped':0,'todo':0}.items():
        found=[line for line in lines if line.startswith('# '+key+' ')]
        need(found==[f'# {key} {count}'],'Evaluator summary mismatch: '+key)
    need([line for line in lines if re.match(r'^\d+\.\.',line)]==[f'1..{len(names)}'],'Evaluator TAP plan mismatch')
    results=[line for line in lines if re.match(r'^(?:ok|not ok)(?:\s|$)',line)]
    need(len(results)==len(names),'Evaluator result count mismatch')
    actual=[]
    for i,line in enumerate(results,1):
        prefix=f'ok {i} - '
        need(line.startswith(prefix),'Evaluator result failed or malformed')
        actual.append(line[len(prefix):])
    need(len(set(actual))==len(actual) and set(actual)==set(names),'Evaluator test identities mismatch')
    return {'status':'passed','testCount':len(actual),'testNames':actual,'evaluatorContractSha256':digest_obj(contract)}


def review_record(gate, body):
    return {'gate':gate,'body':body,'reviewSha256':digest_obj({'gate':gate,'body':body})}


def check_decision(record, decision):
    need(record==review_record(record['gate'],record['body']),'Review digest mismatch')
    need(decision == {'gate':record['gate'],'choice':'approve','reviewSha256':record['reviewSha256']}, 'No matching human approval')


def parse_runner(data, rc, expected=None):
    value=json.loads(data,object_pairs_hook=unique)
    need(isinstance(value,dict) and value.get('workflow_id')=='aw-development','Wrong workflow outcome')
    rid=value.get('run_id'); need(isinstance(rid,str) and re.fullmatch('[0-9a-f]{8}',rid),'Invalid runner ID')
    need(expected is None or rid==expected,'Runner identity changed')
    status=value.get('status')
    need(status in ('paused','completed','aborted','failed'),'Unknown runner status')
    need((rc==0)==(status in ('paused','completed')),'Runner status/exit mismatch')
    if status=='paused':
        g=value.get('current_step_id'); need(g in GATES and value.get('gate',{}).get('step_id')==g and value['gate'].get('choice') is None,'Unknown or invalid gate')
    return value


class Flow:
    def __init__(self, directory, step=None, repo=REPO):
        self.d=directory; self.repo=repo
        need(directory.is_absolute() and directory.resolve(strict=True)==directory,'Unsafe run directory')
        self.step=step or load_step()
        self.agent,self.stage,self.sdd,self.tdd=self.step.modules()
        self.sdd.protected_location(repo,directory)
        self.r=directory/'sdd'
        self.bundle=directory/'bundle'
        self.meta=read(directory/'run.json')
        self.task=self.meta['taskId']; self.base=self.meta['baseCommit']; need(isinstance(self.base,str) and re.fullmatch('[0-9a-f]{40}',self.base),'Invalid run baseline'); self.name='flow-'+directory.name; self.host_name=self.name+'-host'
        self.work=ROOT/'worktrees'/self.name; self.host=ROOT/'worktrees'/self.host_name
        self.logs=directory/'steps'
        self.logs.mkdir(exist_ok=True)

    def bundle_data(self):
        v=self.sdd.validate(self.repo,self.bundle/'package')
        need(v['baseCommit']==self.base and v['taskId']==self.task,'Unexpected baseline/task')
        files=self.sdd.read_package(self.bundle/'package')
        m=json.loads(files['manifest.json'],object_pairs_hook=unique)
        missing={n for n in m['implementationFiles'] if not self.sdd.git(self.repo,'ls-tree','-z',self.base,'--',n)}
        stubs=tree_hashes(self.bundle/'stubs')
        need(set(stubs)==missing,'Stubs must cover exactly new implementation files')
        for n in stubs: self.stage.text_file(self.bundle/'stubs'/n)
        e=self.bundle/'evaluator.mjs'; self.stage.text_file(e)
        contract=evaluator_contract(read(self.bundle/'evaluator-contract.json'))
        need(set(p.name for p in self.bundle.iterdir())=={'package','stubs','evaluator.mjs','evaluator-contract.json'},'Unexpected bundle files')
        data={'validation':v,'stubHashes':stubs,'evaluatorSha256':sha(regular(e)),'evaluatorContract':contract}
        recovery=self.recovery_data()
        if recovery is not None: data['recovery']=recovery
        return data,files,m

    def requirements(self):
        body,_,_=self.bundle_data(); return review_record('requirements-approval',body)

    def verify_requirements(self):
        record=self.requirements(); need(record==read(self.d/'review-requirements-approval.json'),'Requirements changed')
        check_decision(record,read(self.d/'decision-requirements-approval.json'))
        return record

    def manager(self, folder, *args, timeout=120):
        rc=run_command([pinned('manager'),*args],self.repo,folder,timeout)
        good(rc,folder); return output(folder)

    def baseline(self, folder, name):
        data=self.manager(folder,'check',name)
        rows=[]
        for line in data.splitlines():
            try: value=json.loads(line,object_pairs_hook=unique)
            except ValueError: continue
            if isinstance(value,dict) and 'stages' in value: rows.append(value)
        need(len(rows)==1,'Expected one quality-gate JSON result')
        self.step.baseline_ok(rows[0]); return rows[0]

    def recovery_data(self):
        root=self.d/'recovery'
        info=self.meta.get('recovery')
        if info is None:
            need(not root.exists() and not root.is_symlink(),'Unexpected recovery directory')
            return None
        need(isinstance(info,dict) and set(info)=={'sourceRunId','sourceReviewSha256','sourceCheckpointSha256','sourceHashes','testIds','redFailures'},'Invalid recovery metadata')
        need(re.fullmatch('[0-9a-f]{12}',info['sourceRunId']) is not None and info['sourceRunId']!=self.d.name,'Invalid source run')
        need(tree_hashes(root)==info['sourceHashes'],'Imported artifacts changed')
        return info

    def format_drafts(self,s,name,mod,generated,label):
        names=s.tests if name=='tests' else s.impl
        raw=s.drafts(name,names)
        raw_hashes={n:sha(b) for n,b in raw.items()}
        need(raw_hashes==generated['draftHashes'],'Raw draft hashes differ from generation receipt')
        folder=s.run/'formatting'/label; folder.mkdir(parents=True,mode=0o700)
        put(folder/'started.json',{'stage':name,'binding':s.binding,'inputHashes':raw_hashes})
        for n,b in raw.items(): write(folder/'input'/n,b)
        before=s.scope(staging=True)
        common=Path(s.sdd.git(s.work,'rev-parse','--path-format=absolute','--git-common-dir').decode().strip()).resolve(strict=True)
        draft=s.directory/name
        launch=self.agent.command(s.work,common,draft)
        config=[launch[i+1] for i,x in enumerate(launch) if x=='-c']
        runtime=self.agent.RUNTIME
        # Run the installed pinned Prettier under the existing stage profile, with
        # stdin and final project filename for config resolution. Never host-execute it.
        binpath=(s.work/'node_modules/prettier/bin/prettier.cjs').resolve(strict=True)
        need(binpath.is_relative_to(s.work/'node_modules') and binpath.is_file(),'Prettier entrypoint outside provisioned dependencies')
        environment=self.agent.client_env(); self.agent.runtime_check(environment)
        formatted={}
        for i,(n,b) in enumerate(sorted(raw.items()),1):
            worklog=folder/f'file-{i:02}'; worklog.mkdir()
            cmd=[launch[0],'sandbox',*[x for c in config for x in ('-c',c)],'--permission-profile','aw_stage','--cd',str(s.work),'--',str(runtime/'bin/node'),str(binpath),'--stdin-filepath',str(s.path(n))]
            put(worklog/'command.json',list(map(str,cmd)))
            with (worklog/'stdout.log').open('xb') as out,(worklog/'stderr.log').open('xb') as err:
                proc=subprocess.run(cmd,cwd=s.work,env=environment,input=b,stdout=out,stderr=err,timeout=60)
            put(worklog/'exit.json',{'exitCode':proc.returncode})
            good(proc.returncode,worklog)
            result=regular(worklog/'stdout.log')
            need(b'\0' not in result and bool(result.decode('utf-8').strip()),'Invalid formatted output')
            need(s.scope(staging=True)==before and s.drafts(name,names)==raw,'Formatter changed project or drafts')
            formatted[n]=result
        # All formatter outputs validated before any write, only to the assigned drafts.
        for n,b in formatted.items():
            target=draft/n
            fd,tmp=tempfile.mkstemp(prefix='.aw-format-',dir=target.parent)
            try:
                with os.fdopen(fd,'wb') as f: f.write(b)
                os.chmod(tmp,0o644); os.replace(tmp,target)
            finally:
                if os.path.exists(tmp): os.unlink(tmp)
        need(s.scope(staging=True)==before and s.drafts(name,names)==formatted,'Formatting integrity failure')
        if name=='implementation': s.frozen()
        hashes={n:sha(b) for n,b in formatted.items()}
        record={'status':'passed','stage':name,'binding':s.binding,'inputHashes':raw_hashes,'outputHashes':hashes}
        put(folder/'outcome.json',record)
        # Flow Step's draft-ready contract describes the postprocessed draft. The
        # original Agent Adapter outcome (or imported-artifact provenance) is retained.
        return {**generated,'sourceOutcome':generated,'draftHashes':hashes,'formatting':{**record,'evidence':str(folder)}}

    def generate_drafts(self,s,name,mod,feedback,fallback):
        info=self.recovery_data()
        if info is None:
            generated=fallback(s,name,mod,feedback)
            if generated.get('status')!='draft-ready' or generated.get('passed') is not True: return generated
            label=Path(generated['evidence']).name if 'evidence' in generated else 'agent-'+name+'-01'
        else:
            need(feedback is None,'Recovered artifacts failed verification; no automatic LLM retry')
            pending,draft,names,label=self.agent.preflight(s,name,mod)
            need(set(info['sourceHashes'])==s.impl|s.tests,'Recovery scope differs from manifest')
            if name=='implementation':
                red=s.frozen()
                need(red['testIds']==info['testIds'],'Recovered RED test identities differ from original')
                original_failures=info['redFailures']
                actual=read(Path(red['evidence'])/'verdict.json')['failures']
                need(sorted([x['file'],x['name']] for x in actual)==original_failures,'Recovered RED failures differ from original')
            for n in names:
                data=mod.text_file(self.d/'recovery'/n)
                need(sha(data)==info['sourceHashes'][n],'Imported draft changed')
                (draft/n).write_bytes(data)
            need(s.scope(staging=True)==pending['before'],'Import changed project')
            generated={'status':'draft-ready','passed':True,'stage':name,'origin':'recovered-artifact','sourceRunId':info['sourceRunId'],'draftHashes':{n:info['sourceHashes'][n] for n in names}}
            label=label.replace('agent-','import-',1)
        return self.format_drafts(s,name,mod,generated,label)

    def development(self):
        s=self.stage.Stage(self.sdd,self.tdd,self.repo,self.work,self.r)
        d=self.step.Development(self.agent,self.stage,s)
        fallback=d.agent_fn
        d.agent_fn=lambda stage,name,mod,feedback:self.generate_drafts(stage,name,mod,feedback,fallback)
        return d

    def verified_green(self):
        green=self.development().check_green()
        info=self.recovery_data()
        if info is not None: need(green['testIds']==info['testIds'],'Recovered GREEN test identities differ from original')
        return green

    def review_evidence(self):
        d=self.verified_green(); regression=read(self.logs/'regression-eval/outcome.json')
        need(regression['green']==d and regression['status']=='passed','Regression evidence not bound to GREEN')
        need(regression['logHashes']==self.regression_hashes(),'Regression logs changed')
        folder=self.logs/'regression-eval/evaluator'
        verdict=strict_evaluation(output(folder).decode('utf-8'),evaluator_contract(read(self.bundle/'evaluator-contract.json')),read(folder/'exit.json')['exitCode'])
        need(regression['evaluator']==verdict,'Evaluator verdict changed')
        return d

    def regression_hashes(self):
        return {n:tree_hashes(self.logs/'regression-eval'/n) for n in ('quality','evaluator')}

    def executable(self):
        req=self.verify_requirements(); green=self.review_evidence()
        return review_record('executable-review',{'requirementsSha256':req['reviewSha256'],'green':green,'regressionSha256':sha(regular(self.logs/'regression-eval/outcome.json')),'hostStrategy':'fresh-offline-provisioned-worktree; copy only reviewed source and approved package'})

    def authorize(self):
        r=self.executable(); need(r==read(self.d/'review-executable-review.json'),'Executable review changed')
        check_decision(r,read(self.d/'decision-executable-review.json')); return r

    def host_candidate(self, reviewed):
        candidate=reviewed['body']['green']['review']['candidate']; hashes=candidate['sourceHashes']
        self.sdd.check_worktree(self.repo,self.host,self.base)
        active='changes/active/'+self.task
        _,files,_=self.bundle_data()
        need(self.sdd.read_package(self.sdd.safe_path(self.host,active))==files,'Host package changed')
        need(self.sdd.source_hashes(self.host,hashes)==hashes,'Host sources changed')
        need(self.sdd.changed_paths(self.host)==set(hashes)|{active+'/'+n for n in files},'Unexpected host scope')
        return hashes

    def host_artifacts(self):
        return {name:tree_hashes(self.host/name) for name in ('playwright-report','test-results') if (self.host/name).exists()}

    def final_review(self):
        authorized=self.authorize(); self.host_candidate(authorized)
        host=read(self.logs/'host-acceptance/outcome.json')
        need(host['status']=='passed' and host['executableSha256']==authorized['reviewSha256'],'Missing host evidence')
        need(host['logHashes']==tree_hashes(self.logs/'host-acceptance/check') and host['artifactHashes']==self.host_artifacts(),'Host evidence changed')
        return review_record('final-acceptance',{'executableSha256':authorized['reviewSha256'],'implementationReview':authorized['body']['green']['review'],'hostEvidenceSha256':sha(regular(self.logs/'host-acceptance/outcome.json')),'hostWorktree':str(self.host),'integration':'local fast-forward only; no push; retain worktrees for inspection'})

    def accepted(self):
        r=self.final_review(); need(r==read(self.d/'review-final-acceptance.json'),'Final review changed')
        check_decision(r,read(self.d/'decision-final-acceptance.json')); return r

    def dispatch(self, action):
        # Spec Kit calls this only under the operator's active invocation. Never replay a mutation.
        if action in ('test-red','implementation-green','check-green'):
            self.verify_requirements()
            fd=self.step.locked(self.r)
            try:
                d=self.development()
                return self.verified_green() if action=='check-green' else d.step(action)
            finally: os.close(fd)
        folder=self.logs/action; folder.mkdir(mode=0o700)
        put(folder/'started.json',{'action':action})
        out=self.execute(action,folder)
        put(folder/'outcome.json',out)
        return out

    def execute(self, action, folder):
        if action=='validate-change':
            r=self.requirements(); put(self.d/'review-requirements-approval.json',r); return r
        if action=='approve-requirements':
            r=self.verify_requirements(); return self.sdd.approve(self.repo,self.bundle/'package',self.r,r['body']['validation']['packageSha256'])
        if action=='prepare-development':
            r=self.verify_requirements(); v,files,m=self.sdd.load_approved(self.repo,self.r)
            self.manager(folder/'create','create',self.name,'--branch','feat/'+self.task+'-'+self.d.name)
            self.manager(folder/'provision','provision',self.name)
            baseline=self.baseline(folder/'baseline',self.name); put(self.r/'baseline.json',baseline)
            for n,data in files.items(): write(self.work/'changes/active'/self.task/n,data)
            for n,h in r['body']['stubHashes'].items():
                data=regular(self.bundle/'stubs'/n); need(sha(data)==h,'Stub changed'); write(self.sdd.safe_path(self.work,n),data)
            s=self.stage.Stage(self.sdd,self.tdd,self.repo,self.work,self.r)
            s.no_stage(); seeds=s.scope(); need(all(seeds[n] is not None for n in s.impl),'Missing contract')
            rc=run_command([pinned('launcher'),'probe',self.work,'./scripts/aw','run','typecheck'],self.work,folder/'contract-typecheck',60)
            good(rc,folder/'contract-typecheck'); need(s.scope()==seeds,'Contract changed during typecheck')
            ready={'schemaVersion':1,'binding':s.binding,'seedHashes':seeds,'baselineSha256':sha(regular(self.r/'baseline.json'))}
            put(self.r/'development-ready.json',ready); return {'status':'passed','ready':ready}
        if action=='regression-eval':
            self.verify_requirements(); green=self.verified_green(); self.baseline(folder/'quality',self.name)
            need(self.verified_green()==green,'Regression changed candidate')
            evaluator=self.work/'.aw-independent-evaluator.mjs'; data=regular(self.bundle/'evaluator.mjs'); contract=evaluator_contract(read(self.bundle/'evaluator-contract.json'))
            write(evaluator,data)
            try:
                rc=run_command([pinned('launcher'),'probe',self.work,'node','--test','--test-isolation=none','--test-reporter=tap',evaluator.name],self.work,folder/'evaluator',60)
                need(regular(evaluator)==data,'Evaluator changed during execution')
            finally:
                evaluator.unlink()
            need(self.verified_green()==green,'Evaluation changed candidate')
            self.verify_requirements()
            verdict=strict_evaluation(output(folder/'evaluator').decode('utf-8'),contract,rc)
            return {'status':'passed','green':green,'evaluator':verdict,'logHashes':self.regression_hashes()}
        if action=='prepare-executable-review':
            r=self.executable(); put(self.d/'review-executable-review.json',r); return r
        if action=='authorize-host': return self.authorize()
        if action=='host-acceptance':
            authorized=self.authorize(); candidate=authorized['body']['green']['review']['candidate']; hashes=candidate['sourceHashes']
            self.manager(folder/'create','create',self.host_name,'--branch','eval/host-'+self.d.name)
            self.manager(folder/'provision','provision',self.host_name)
            _,files,_=self.bundle_data()
            for n,data in files.items(): write(self.host/'changes/active'/self.task/n,data)
            for n,h in hashes.items():
                data=regular(self.sdd.safe_path(self.work,n)); need(sha(data)==h,'Reviewed source changed')
                dest=self.sdd.safe_path(self.host,n); dest.parent.mkdir(parents=True,exist_ok=True)
                if dest.exists(): need(dest.is_file() and dest.stat().st_nlink==1,'Unsafe host target'); dest.write_bytes(data)
                else: write(dest,data)
            self.host_candidate(authorized)
            self.manager(folder/'check','accept',self.host_name,'--reviewed',timeout=240)
            self.host_candidate(authorized); need(self.authorize()==authorized,'Reviewed candidate changed')
            return {'status':'passed','executableSha256':authorized['reviewSha256'],'logHashes':tree_hashes(folder/'check'),'artifactHashes':self.host_artifacts()}
        if action=='prepare-acceptance-review':
            r=self.final_review(); put(self.d/'review-final-acceptance.json',r); return r
        if action=='record-acceptance':
            r=self.accepted(); return self.sdd.accept(self.repo,self.work,self.r,r['body']['implementationReview']['reviewSha256'])
        if action=='sync-spec':
            r=read(self.d/'review-final-acceptance.json'); check_decision(r,read(self.d/'decision-final-acceptance.json'))
            return self.sdd.sync(self.repo,self.work,self.r)
        if action=='integrate':
            return self.integrate(folder)
        if action=='cleanup':
            result=read(self.logs/'integrate/outcome.json'); need(result['status']=='integrated','Integration missing')
            need(self.sdd.git(self.repo,'rev-parse','HEAD').decode().strip()==result['commit'],'Main changed after integration')
            # No deletion of possibly useful generated evidence. Operator may remove reviewed trees later.
            return {'status':'passed','retainedWorktrees':[str(self.work),str(self.host)],'cleanup':'retained for explicit operator review'}
        raise ValueError('Unknown action')

    def integrate(self,folder):
        r=read(self.d/'review-final-acceptance.json'); check_decision(r,read(self.d/'decision-final-acceptance.json'))
        v,files,_=self.sdd.load_approved(self.repo,self.r)
        current=r['body']['implementationReview']; hashes=current['candidate']['sourceHashes']
        need(read(self.r/'acceptance.json')=={'kind':'implementation-acceptance','review':current},'Acceptance changed')
        sync=read(self.r/'sync-completed.json')
        need(sync['status']=='synchronized' and sync['reviewSha256']==current['reviewSha256'] and sync['specChanges']==v['specChanges'],'Sync mismatch')
        self.sdd.check_worktree(self.repo,self.work,self.base)
        archive='changes/archive/'+self.task
        need(self.sdd.read_package(self.sdd.safe_path(self.work,archive))==files,'Archive changed')
        expected={**hashes,**{n:i['afterSha256'] for n,i in v['specChanges'].items()},**{archive+'/'+n:sha(data) for n,data in files.items()}}
        need(self.sdd.changed_paths(self.work)==set(expected) and self.sdd.source_hashes(self.work,expected)==expected,'Final scope/content mismatch')
        # The synchronized documents must pass the final sandbox gate too.
        self.baseline(folder/'final-quality',self.name)
        need(self.sdd.changed_paths(self.work)==set(expected) and self.sdd.source_hashes(self.work,expected)==expected,'Final quality gate changed candidate')
        executable=read(self.d/'review-executable-review.json')
        check_decision(executable,read(self.d/'decision-executable-review.json'))
        need(executable['reviewSha256']==r['body']['executableSha256'],'Executable approval differs from final acceptance')
        host=read(self.logs/'host-acceptance/outcome.json')
        need(sha(regular(self.logs/'host-acceptance/outcome.json'))==r['body']['hostEvidenceSha256'] and host['logHashes']==tree_hashes(self.logs/'host-acceptance/check') and host['artifactHashes']==self.host_artifacts(),'Host acceptance evidence changed')
        self.host_candidate(executable)
        need(not self.sdd.git(self.repo,'status','--porcelain','--untracked-files=all'),'Main dirty')
        # Use the host's configured Git identity; no hooks. Git is not run on the agent's behalf.
        def gitcmd(cwd, name, *args):
            dest=folder/name; rc=run_command(['/usr/bin/git','-c','core.hooksPath=/dev/null',*args],cwd,dest,45); good(rc,dest)
        gitcmd(self.work,'stage','add','--',*sorted(expected))
        staged=self.sdd.git(self.work,'diff','--cached','--name-only','--no-renames','-z',self.base,'--').decode().split('\0')[:-1]
        need(set(staged)==set(expected),'Staged scope mismatch')
        for n,h in expected.items(): need(sha(self.sdd.git(self.work,'show',':'+n))==h,'Staged content mismatch: '+n)
        gitcmd(self.work,'commit','commit','-m','feat: '+self.task)
        commit=self.sdd.git(self.work,'rev-parse','HEAD').decode().strip()
        need(self.sdd.git(self.work,'rev-parse',commit+'^').decode().strip()==self.base,'Unexpected commit parent')
        committed=self.sdd.git(self.work,'diff','--name-only','--no-renames','-z',self.base,commit,'--').decode().split('\0')[:-1]
        need(set(committed)==set(expected),'Committed scope mismatch')
        for n,h in expected.items(): need(sha(self.sdd.git(self.work,'show',commit+':'+n))==h,'Committed content mismatch: '+n)
        need(not self.sdd.git(self.work,'status','--porcelain','--untracked-files=all'),'Feature dirty after commit')
        need(self.sdd.git(self.repo,'rev-parse','HEAD').decode().strip()==self.base and not self.sdd.git(self.repo,'status','--porcelain','--untracked-files=all'),'Main advanced or dirty')
        gitcmd(self.repo,'merge','merge','--ff-only',commit)
        need(self.sdd.git(self.repo,'rev-parse','HEAD').decode().strip()==commit and not self.sdd.git(self.repo,'status','--porcelain','--untracked-files=all'),'Main integration mismatch')
        return {'status':'integrated','commit':commit,'files':expected}


def dispatcher(directory):
    # Spec Kit runs from the protected directory, never from the feature worktree.
    script=Path(__file__).resolve(strict=True)
    return ('#!/bin/sh\nset -eu\nexport HOME='+shlex.quote(str(HOME))+'\nexec /usr/bin/python3 '+shlex.quote(str(script))+' _step '+shlex.quote(str(directory))+' "$@"\n').encode()


def verify_runtime(directory):
    meta=read(directory/'run.json')
    need(sha(regular(Path(__file__).resolve(strict=True)))==meta['cliSha256'],'CLI changed since run start')
    need(regular(directory/'workflow.yml')==regular(pinned('yaml')),'Workflow definition changed')
    need(regular(directory/'aw-step')==dispatcher(directory),'Dispatcher changed')
    for key in PINS: pinned(key)
    # Validate dependent adapter pins before running any stage.
    load_step().modules()
    v=subprocess.check_output([str(VENV/'bin/python'),'-c','from importlib.metadata import version; print(version("specify-cli"))'],env=env(),stdin=subprocess.DEVNULL,timeout=15,text=True).strip()
    need(v=='1.4.8','Unexpected Spec Kit version')


def checkpoint(directory,result):
    state=directory/'.specify/workflows/runs'/result['run_id']
    need(state.is_dir(),'Missing Spec Kit state')
    return {'outcome':result,'stateHashes':tree_hashes(state)}


def last(directory):
    need(not (directory/'inflight.json').exists(),'Unfinished invocation; manual recovery required')
    r=read(directory/'last.json'); need(checkpoint(directory,r['outcome'])==r,'Spec Kit state changed')
    return r['outcome']


def invoke(directory,previous=None,choice=None):
    verify_runtime(directory)
    token=uuid.uuid4().hex
    put(directory/'inflight.json',{'token':token,'previous':previous,'choice':choice})
    logs=directory/'invocations'; logs.mkdir(exist_ok=True)
    folder=logs/token
    runner_env=env(directory/'runner-home')
    runner_env.update(PATH=f'{VENV}/bin:/usr/bin:/bin',AW_FLOW_INVOCATION=token)
    args=[str(VENV/'bin/specify'),'workflow']
    if previous is None:
        args+=['run','./workflow.yml']
    else:
        args+=['resume',previous['run_id'],'--input',GATES[previous['current_step_id']]+'='+choice]
    rc=run_command(args+['--json'],directory,folder,1800,runner_env)
    result=parse_runner(output(folder),rc,previous['run_id'] if previous else None)
    if result['status']=='paused':
        review=read(directory/('review-'+result['current_step_id']+'.json'))
        need(review['gate']==result['current_step_id'],'Missing gate review record')
    atomic(directory/'last.json',checkpoint(directory,result))
    (directory/'inflight.json').unlink()
    return result


def report(directory,result):
    data={'runId':directory.name,'runnerId':result['run_id'],'status':result['status'],'currentStep':result.get('current_step_id'),'evidence':str(directory)}
    if result['status']=='paused':
        review_path=directory/('review-'+result['current_step_id']+'.json')
        r=read(review_path)
        data.update(reviewSha256=r['reviewSha256'],review=str(review_path),bundle=str(directory/'bundle'))
        if r['gate']!='requirements-approval':
            data['worktree']=str(ROOT/'worktrees'/('flow-'+directory.name))
        if r['gate']=='final-acceptance':
            data['hostWorktree']=r['body']['hostWorktree']
    elif result['status']=='completed':
        data['integration']=read(directory/'steps/integrate/outcome.json')
        data['retainedWorktrees']=read(directory/'steps/cleanup/outcome.json')['retainedWorktrees']
    if 'error' in result: data['error']=result['error']
    print(json.dumps(data,indent=2,ensure_ascii=False))
    return 0 if result['status'] in ('completed','paused','aborted') else 1


def ensure_root():
    need(FLOW.is_dir() and FLOW.resolve(strict=True)==FLOW,'Missing protected flow directory')
    RUNS.mkdir(mode=0o700,exist_ok=True)
    need(RUNS.resolve(strict=True)==RUNS,'Unsafe runs directory')


def run_dir(identifier):
    need(re.fullmatch('[0-9a-f]{12}',identifier) is not None,'Invalid operator run ID')
    directory=RUNS/identifier
    need(directory.is_dir() and directory.resolve(strict=True)==directory,'Unknown run ID')
    return directory


def start(package,stubs,evaluator,contract_path,recovery=None):
    for key in PINS: pinned(key)
    step=load_step(); _,stage,sdd,_=step.modules()
    package=package.absolute(); stubs=stubs.absolute(); evaluator=evaluator.absolute()
    need(package.resolve(strict=True)==package and stubs.resolve(strict=True)==stubs and evaluator.resolve(strict=True)==evaluator,'Use canonical input paths')
    valid=sdd.validate(REPO,package); base=valid['baseCommit']
    contract=evaluator_contract(read(contract_path.absolute()))
    files=sdd.read_package(package); stub_hashes=tree_hashes(stubs)
    data=stage.text_file(evaluator)
    manifest=json.loads(files['manifest.json'],object_pairs_hook=unique)
    missing={n for n in manifest['implementationFiles'] if not sdd.git(REPO,'ls-tree','-z',base,'--',n)}
    need(set(stub_hashes)==missing,'Stubs must cover exactly new implementation files')
    directory=RUNS/uuid.uuid4().hex[:12]; sdd.protected_location(REPO,directory); directory.mkdir(mode=0o700)
    print('Run directory: '+str(directory),file=sys.stderr,flush=True)
    bundle=directory/'bundle'; bundle.mkdir(); (bundle/'stubs').mkdir()
    for n,b in files.items(): write(bundle/'package'/n,b)
    for n,h in stub_hashes.items():
        b=stage.text_file(stubs/n); need(sha(b)==h,'Stub changed during snapshot'); write(bundle/'stubs'/n,b)
    write(bundle/'evaluator.mjs',data); put(bundle/'evaluator-contract.json',contract)
    meta={'taskId':valid['taskId'],'baseCommit':base,'cliSha256':sha(regular(Path(__file__).resolve(strict=True)))}
    if recovery is not None:
        info,raw=recovery
        for n,b in raw.items(): write(directory/'recovery'/n,b)
        meta['recovery']=info
    put(directory/'run.json',meta)
    write(directory/'workflow.yml',regular(pinned('yaml')))
    write(directory/'aw-step',dispatcher(directory)); (directory/'aw-step').chmod(0o700)
    (directory/'runner-home').mkdir()
    return report(directory,invoke(directory))


def recover(source):
    # Same-version, format-only recovery. Old runs remain with their pinned CLI.
    verify_runtime(source)
    result=last(source)
    need(result['status']=='failed' and result['current_step_id']=='regression-eval','Not a terminal regression failure')
    f=Flow(source); f.verify_requirements()
    q=source/'steps/regression-eval/quality'
    need(read(q/'exit.json')=={'exitCode':1},'Unexpected quality exit')
    rows=[]
    for line in output(q).splitlines():
        try: obj=json.loads(line,object_pairs_hook=unique)
        except ValueError: continue
        if isinstance(obj,dict) and 'stages' in obj: rows.append(obj)
    need(len(rows)==1 and rows[0]['failedStage']=='format:check' and rows[0]['status']=='failed','Not a format-only failure')
    need([(x['name'],x['status']) for x in rows[0]['stages']]==[('typecheck','passed'),('lint','passed'),('format:check','failed'),('test','skipped')],'Unexpected quality stage results')
    need(not (source/'steps/regression-eval/evaluator').exists() and not (source/'steps/host-acceptance').exists(),'Source has later execution evidence')
    fd=f.step.locked(f.r)
    try:
        d=f.development(); green=d.check_green(); stage=d.stage
        red=d.get('test-red'); frozen=stage.frozen()
        need(red['status']=='passed' and red['gate']['status']=='EXPECTED_FAILURE' and d.validate_gate(red['gate'],'red')==frozen['evidenceHashes']==red['gateEvidenceHashes'],'Original RED not verified')
        hashes=green['review']['candidate']['sourceHashes']
        need(set(hashes)==stage.tests|stage.impl,'Recovery requires all declared sources in original candidate')
        raw={n:f.stage.text_file(stage.path(n)) for n in hashes}
        need({n:sha(b) for n,b in raw.items()}==hashes,'Original candidate changed')
        info={'sourceRunId':source.name,'sourceReviewSha256':green['review']['reviewSha256'],'sourceCheckpointSha256':sha(regular(source/'last.json',8*MAX)),'sourceHashes':hashes,'testIds':green['testIds'],'redFailures':sorted([x['file'],x['name']] for x in red['gate']['failures'])}
    finally: os.close(fd)
    return start(f.bundle/'package',f.bundle/'stubs',f.bundle/'evaluator.mjs',f.bundle/'evaluator-contract.json',(info,raw))


def decide(directory,choice,expected):
    result=last(directory); need(result['status']=='paused','Only a paused run accepts a decision')
    verify_runtime(directory)
    gate=result['current_step_id']; record=read(directory/('review-'+gate+'.json'))
    need(record['gate']==gate,'Gate binding mismatch')
    if choice=='approve':
        need(expected==record['reviewSha256'],'Approval must name exact review SHA256')
        f=Flow(directory)
        actual={'requirements-approval':f.requirements,'executable-review':f.executable,'final-acceptance':f.final_review}[gate]()
        need(actual==record,'Reviewed artifacts changed')
    # Do not silently retry a partially processed approval.
    put(directory/('decision-'+gate+'.json'),{'gate':gate,'choice':choice,'reviewSha256':record['reviewSha256']})
    return report(directory,invoke(directory,result,choice))


def internal(directory,action):
    need(directory==run_dir(directory.name),'Invalid dispatcher directory')
    active=read(directory/'inflight.json')
    need(os.environ.get('AW_FLOW_INVOCATION')==active['token'],'No active trusted runner invocation')
    need(regular(directory/'aw-step')==dispatcher(directory),'Dispatcher changed')
    # Gate approval is checked by the concrete stage, not by an agent report.
    f=Flow(directory); result=f.dispatch(action)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return result.get('exitCode',0)


def self_test():
    passed=0
    def check(label,fn,invalid=False):
        nonlocal passed
        try: fn()
        except (ValueError,OSError,KeyError,TypeError):
            if not invalid: raise
        else:
            need(not invalid,'Expected rejection: '+label)
        passed+=1; print('PASS:',label)
    r=review_record('requirements-approval',{'package':'a','stubHashes':{'x':'b'},'evaluator':'c'})
    d={'gate':'requirements-approval','choice':'approve','reviewSha256':r['reviewSha256']}
    check('matching review approval',lambda:check_decision(r,d))
    check('wrong gate',lambda:check_decision(r,{**d,'gate':'final-acceptance'}),True)
    check('rejection cannot authorize',lambda:check_decision(r,{**d,'choice':'reject'}),True)
    for key in r['body']:
        check('changed '+key,lambda k=key:check_decision(review_record(r['gate'],{**r['body'],k:'changed'}),d),True)
    paused={'workflow_id':'aw-development','run_id':'1234abcd','status':'paused','current_step_id':'requirements-approval','gate':{'step_id':'requirements-approval','choice':None}}
    check('paused not completed',lambda:need(parse_runner(encode(paused),0)['status']=='paused','wrong'))
    check('runner identity',lambda:parse_runner(encode(paused),0,'1234abce'),True)
    check('unknown gate',lambda:parse_runner(encode({**paused,'current_step_id':'other'}),0),True)
    check('nonzero paused',lambda:parse_runner(encode(paused),1),True)
    check('zero failed',lambda:parse_runner(encode({**paused,'status':'failed'}),0),True)
    check('rejected workflow',lambda:parse_runner(encode({**paused,'status':'aborted'}),1))
    check('unknown state',lambda:parse_runner(encode({**paused,'status':'running'}),0),True)
    check('duplicate JSON key',lambda:parse_runner(b'{"status":"paused","status":"completed"}',0),True)
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp).resolve(); state=root/'.specify/workflows/runs/1234abcd'; state.mkdir(parents=True)
        write(state/'state.json',b'{}'); put(root/'last.json',checkpoint(root,paused))
        check('checkpoint unchanged',lambda:need(last(root)==paused,'wrong checkpoint'))
        (state/'state.json').write_bytes(b'{"changed":true}')
        check('checkpoint changed',lambda:last(root),True)
        atomic(root/'last.json',checkpoint(root,paused)); put(root/'inflight.json',{})
        check('interrupted invocation blocked',lambda:last(root),True)
        (root/'inflight.json').unlink()
        check('exclusive receipt',lambda:put(root/'last.json',{}),True)
        f=root/'real'; f.write_bytes(b'x'); (root/'link').symlink_to(f)
        check('symlink rejected',lambda:regular(root/'link'),True)
        os.link(f,root/'hardlink')
        check('hardlink rejected',lambda:regular(f),True)
        fd=locked(root/'lock')
        try: check('operator lock',lambda:locked(root/'lock'),True)
        finally: os.close(fd)
    contract={'schemaVersion':1,'testNames':['first','second']}
    tap='TAP version 13\nok 1 - first\nok 2 - second\n1..2\n# tests 2\n# pass 2\n# fail 0\n# cancelled 0\n# skipped 0\n# todo 0\n'
    check('strict evaluator exact identities',lambda:need(strict_evaluation(tap,contract,0)['testCount']==2,'wrong count'))
    for label,bad in {
        'file-only TAP':tap.replace('ok 1 - first\nok 2 - second','ok 1 - evaluator.mjs'),
        'wrong count':tap.replace('# tests 2','# tests 1'),
        'wrong pass count':tap.replace('# pass 2','# pass 1'),
        'skipped':tap.replace('# skipped 0','# skipped 1'),
        'cancelled':tap.replace('# cancelled 0','# cancelled 1'),
        'todo':tap.replace('# todo 0','# todo 1'),
        'failed':tap.replace('# fail 0','# fail 1'),
        'wrong identity':tap.replace('ok 2 - second','ok 2 - other'),
        'duplicate identity':tap.replace('ok 2 - second','ok 2 - first'),
        'duplicate summary':tap+'# tests 2\n',
        'missing plan':tap.replace('1..2\n',''),
        'not ok':tap.replace('ok 2 - second','not ok 2 - second'),
        'wrong numbering':tap.replace('ok 2 - second','ok 3 - second'),
    }.items(): check('strict evaluator rejects '+label,lambda bad=bad:strict_evaluation(bad,contract,0),True)
    check('strict evaluator rejects nonzero exit',lambda:strict_evaluation(tap,contract,1),True)
    check('duplicate contract names',lambda:evaluator_contract({'schemaVersion':1,'testNames':['x','x']}),True)
    check('empty contract',lambda:evaluator_contract({'schemaVersion':1,'testNames':[]}),True)
    check('contract tamper',lambda:check_decision(review_record('requirements-approval',{'evaluatorContract':contract}),{'gate':'requirements-approval','choice':'approve','reviewSha256':review_record('requirements-approval',{'evaluatorContract':{'schemaVersion':1,'testNames':['other']}})['reviewSha256']}),True)
    print(f'FLOW CLI SELF-TEST PASSED ({passed}/{passed})')


def integration_test():
    """Real SDD/Stage/Flow Step/Git, fake external runner/manager/agent/test execution.
    No access to the real project, no host execution of agent code, no LLM.
    """
    global ROOT, PINS, run_command
    here=Path(__file__).resolve().parent
    bundled=here/'aw-flow-step-v0.1.py'
    if bundled.is_file():
        need(sha(regular(bundled))==PINS['step'][1],'Unreviewed bundled step adapter')
        step=ModuleType('aw_flow_step_test'); step.__file__=str(bundled)
        exec(compile(regular(bundled),str(bundled),'exec'),step.__dict__)
    else: step=load_step()
    agent,stage,sdd,_=step.modules(test=True)
    old_root,old_pins,real_run=ROOT,PINS,run_command
    real_subprocess_run=subprocess.run; real_runtime_check=agent.runtime_check
    passed=0
    def check(label,ok):
        nonlocal passed
        need(ok,label); passed+=1; print('PASS:',label,flush=True)
    def reject(label,fn):
        try: fn()
        except (ValueError,OSError,KeyError,TypeError): check(label,True)
        else: raise ValueError('Expected rejection: '+label)
    try:
        with tempfile.TemporaryDirectory(prefix='aw-flow-cli-test-') as tmp:
            root=Path(tmp).resolve(); ROOT=root/'project'; ROOT.mkdir(); (ROOT/'worktrees').mkdir(); repo=ROOT/'main'; repo.mkdir()
            sdd.git(repo,'init','-q','--initial-branch=main','--template='); sdd.git(repo,'config','user.name','Workflow Test'); sdd.git(repo,'config','user.email','workflow@example.invalid')
            (repo/'src').mkdir(); (repo/'src/old.ts').write_text('export const old = 1\n'); (repo/'.gitignore').write_text('playwright-report/\ntest-results/\nnode_modules/\n')
            sdd.git(repo,'add','.'); sdd.git(repo,'commit','-qm','base'); base=sdd.git(repo,'rev-parse','HEAD').decode().strip()
            dummy=root/'mock-launcher'; dummy.write_bytes(b'fake'); PINS={**PINS,'launcher':(dummy,sha(b'fake'))}
            baseline={'schemaVersion':1,'status':'passed','failedStage':None,'stages':[{'name':n,'status':'passed','exitCode':0} for n in ('typecheck','lint','format:check','test')]}
            class Gate:
                def run_gate(self,phase,work,tests):
                    d=Path(tempfile.mkdtemp(dir=root)); result=dict(schemaVersion=1,phase=phase,passed=True,status='EXPECTED_FAILURE' if phase=='red' else 'PASSED',evidence=str(d),testIds=[dict(file=tests[0],name='contract')],failures=[dict(file=tests[0],name='contract',message='AssertionError: expected 0 to be 1')] if phase=='red' else [])
                    for n in ('report.json','guard.json','command.json'): put(d/n,{})
                    put(d/'verdict.json',result); return result
            gate=Gate()
            def fake_agent(s,name,mod,feedback):
                paths=s.tests if name=='tests' else s.impl
                for n in paths: (s.directory/name/n).write_text('// '+name+'  \n')
                return {'status':'draft-ready','passed':True,'stage':name,'draftHashes':{n:sha((s.directory/name/n).read_bytes()) for n in paths}}
            class Proxy:
                modules=staticmethod(lambda:(agent,stage,sdd,gate))
                locked=staticmethod(step.locked)
                baseline_ok=staticmethod(step.baseline_ok)
                Development=staticmethod(lambda a,m,s:step.Development(a,m,s,lambda *args:{'mock':True},fake_agent))
            def fake_run(argv,cwd,folder,timeout,environment=None):
                if Path(argv[0])!=dummy: return real_run(argv,cwd,folder,timeout,environment)
                folder.mkdir(); put(folder/'command.json',list(map(str,argv)))
                (folder/'stdout.log').write_text('TAP version 13\nok 1 - contract\n1..1\n# tests 1\n# pass 1\n# fail 0\n# cancelled 0\n# skipped 0\n# todo 0\n' if 'node' in argv else 'typecheck passed\n'); (folder/'stderr.log').write_text(''); put(folder/'exit.json',{'exitCode':0}); return 0
            run_command=fake_run
            agent.runtime_check=lambda environment:None
            def fake_formatter(argv,*args,**kwargs):
                if len(argv)>1 and argv[1]=='sandbox' and '--stdin-filepath' in argv:
                    assert '--permission-profile' in argv and argv[argv.index('--permission-profile')+1]=='aw_stage'
                    assert Path(argv[-1]).is_relative_to(kwargs['cwd']) and '.aw-stage' not in argv[-1]
                    raw=kwargs['input']; kwargs['stdout'].write(b'\n'.join(line.rstrip() for line in raw.splitlines())+b'\n')
                    return subprocess.CompletedProcess(argv,0)
                return real_subprocess_run(argv,*args,**kwargs)
            subprocess.run=fake_formatter
            class FixtureFlow(Flow):
                def manager(self,folder,*args,timeout=120):
                    folder.mkdir(); put(folder/'command.json',list(args)); result=b''
                    if args[0]=='create': sdd.git(repo,'worktree','add','-qb',args[3],str(ROOT/'worktrees'/args[1]))
                    elif args[0]=='provision': write(ROOT/'worktrees'/args[1]/'node_modules/prettier/bin/prettier.cjs',b'// mock formatter')
                    elif args[0]=='check': result=(json.dumps(baseline)+'\n').encode()
                    elif args[0]=='accept':
                        target=ROOT/'worktrees'/args[1]/'test-results'; target.mkdir(); (target/'evidence.txt').write_text('fixture')
                    (folder/'stdout.log').write_bytes(result); (folder/'stderr.log').write_text(''); put(folder/'exit.json',{'exitCode':0}); return result
            d=root/'123456789abc'; d.mkdir(); bundle=d/'bundle'; (bundle/'package').mkdir(parents=True); (bundle/'stubs/src').mkdir(parents=True)
            pkg=bundle/'package'; task='999-cli-fixture'
            for n in ('proposal.md','plan.md','acceptance.md'): write(pkg/n,b'# Fixture\n')
            put(pkg/'manifest.json',dict(schemaVersion=1,taskId=task,baseCommit=base,specFiles=['specs/new.md'],implementationFiles=['src/new.ts'],testFiles=['src/new.test.ts'],agent=dict(model='gpt-6.2-sol',reasoningEffort='low'),limits=dict(implementationAttempts=1,agentTimeoutSeconds=180)))
            write(pkg/'spec.patch',b'diff --git a/specs/new.md b/specs/new.md\nnew file mode 100644\n--- /dev/null\n+++ b/specs/new.md\n@@ -0,0 +1 @@\n+# New\n')
            write(bundle/'stubs/src/new.ts',b'export const value = 0\n'); write(bundle/'evaluator.mjs',b'// Reviewed evaluator fixture\n'); put(bundle/'evaluator-contract.json',{'schemaVersion':1,'testNames':['contract']}); put(d/'run.json',{'taskId':task,'baseCommit':base})
            f=FixtureFlow(d,Proxy(),repo)
            def decision(gate):
                r=read(d/('review-'+gate+'.json')); put(d/('decision-'+gate+'.json'),{'gate':gate,'choice':'approve','reviewSha256':r['reviewSha256']})
            f.dispatch('validate-change'); check('requirements review prepared',not f.work.exists()); reject('requirements approval mandatory',f.verify_requirements)
            decision('requirements-approval'); path=bundle/'evaluator.mjs'; original=path.read_bytes(); path.write_bytes(b'// changed\n'); reject('evaluator change blocks approval',f.verify_requirements); path.write_bytes(original)
            cp=bundle/'evaluator-contract.json'; original_contract=cp.read_bytes(); cp.write_bytes(encode({'schemaVersion':1,'testNames':['changed']})); reject('evaluator contract tamper blocks approval',f.verify_requirements); cp.write_bytes(original_contract)
            f.dispatch('approve-requirements'); f.dispatch('prepare-development'); check('prepared worktree and contract',f.development().ready['seedHashes']['src/new.ts']==sha(b'export const value = 0\n'))
            rr0=f.dispatch('test-red'); check('mock RED through actual stage',rr0['exitCode']==0)
            check('test formatting before freeze',rr0['agent']['sourceOutcome']['draftHashes']!=rr0['agent']['draftHashes'] and rr0['promotion']['hashes']==rr0['agent']['draftHashes'] and f.development().stage.frozen()['testHashes']==rr0['agent']['draftHashes'])
            gg0=f.dispatch('implementation-green'); check('mock GREEN through actual stage',gg0['exitCode']==0)
            check('implementation formatting before GREEN',gg0['agent']['sourceOutcome']['draftHashes']!=gg0['agent']['draftHashes'] and gg0['promotion']['hashes']==gg0['agent']['draftHashes'])
            f.dispatch('check-green'); verdict=f.dispatch('regression-eval'); check('strict evaluation bound to regression',verdict['evaluator']['testNames']==['contract']); check('Node isolation flag set','--test-isolation=none' in read(d/'steps/regression-eval/evaluator/command.json')); f.dispatch('prepare-executable-review')
            # Exercise new-run import and binding with real Stage and frozen tests.
            imported=f.development().stage
            oldgreen=f.verified_green(); source_hashes=oldgreen['review']['candidate']['sourceHashes']
            info={'sourceRunId':d.name,'sourceReviewSha256':oldgreen['review']['reviewSha256'],'sourceCheckpointSha256':'fixture','sourceHashes':source_hashes,'testIds':oldgreen['testIds'],'redFailures':[['src/new.test.ts','contract']]}
            new=root/'abcdef123456'; new.mkdir()
            import shutil
            shutil.copytree(bundle,new/'bundle')
            for n in source_hashes: write(new/'recovery'/n,imported.path(n).read_bytes())
            put(new/'run.json',{'taskId':task,'baseCommit':base,'recovery':info})
            rflow=FixtureFlow(new,Proxy(),repo)
            rflow.dispatch('validate-change'); rrec=read(new/'review-requirements-approval.json')
            check('recovery provenance bound to approval',rrec['body']['recovery']==info)
            path=new/'recovery/src/new.test.ts'; saved=path.read_bytes(); path.write_bytes(b'changed')
            reject('recovery artifact tamper rejected',rflow.requirements); path.write_bytes(saved)
            put(new/'decision-requirements-approval.json',{'gate':'requirements-approval','choice':'approve','reviewSha256':rrec['reviewSha256']})
            rflow.dispatch('approve-requirements'); rflow.dispatch('prepare-development')
            rr=rflow.dispatch('test-red'); check('imported RED no agent',rr['exitCode']==0 and rr['agent']['origin']=='recovered-artifact')
            rg=rflow.dispatch('implementation-green'); check('imported GREEN no agent',rg['exitCode']==0 and rg['agent']['origin']=='recovered-artifact')
            check('recovery identities preserved',rflow.verified_green()['testIds']==info['testIds'])
            check('original candidate unchanged',f.verified_green()==oldgreen)
            reject('host approval mandatory',f.authorize); decision('executable-review'); f.dispatch('authorize-host'); f.dispatch('host-acceptance'); f.dispatch('prepare-acceptance-review'); reject('final approval mandatory',f.accepted)
            decision('final-acceptance'); report_path=f.host/'test-results/evidence.txt'; report_path.write_text('tampered'); reject('host artifact change blocks acceptance',f.accepted); report_path.write_text('fixture')
            f.dispatch('record-acceptance'); f.dispatch('sync-spec'); check('living spec and archive applied', (f.work/'specs/new.md').read_text()=='# New\n' and (f.work/'changes/archive'/task/'manifest.json').is_file())
            result=f.dispatch('integrate'); check('actual Git fast-forward',sdd.git(repo,'rev-parse','HEAD').decode().strip()==result['commit']); check('integrated source and spec', (repo/'src/new.ts').read_text()=='// implementation\n' and (repo/'specs/new.md').read_text()=='# New\n'); check('clean main',not sdd.git(repo,'status','--porcelain')); check('cleanup retains worktrees',len(f.dispatch('cleanup')['retainedWorktrees'])==2)
            # Start preparation on a different commit without changing any globals.
            newer=result['commit']; reject('old baseline cannot be reused',rflow.requirements)
            second=root/'abcdef123457'; second.mkdir(); b2=second/'bundle'; (b2/'package').mkdir(parents=True); (b2/'stubs').mkdir()
            for n in ('proposal.md','plan.md','acceptance.md'): write(b2/'package'/n,b'# Second fixture\n')
            m2=read(pkg/'manifest.json'); m2.update(taskId='998-next-fixture',baseCommit=newer,specFiles=['specs/next.md'],implementationFiles=['src/new.ts'],testFiles=['src/new.test.ts']); put(b2/'package/manifest.json',m2)
            write(b2/'package/spec.patch',b'diff --git a/specs/next.md b/specs/next.md\nnew file mode 100644\n--- /dev/null\n+++ b/specs/next.md\n@@ -0,0 +1 @@\n+# Next\n')
            write(b2/'evaluator.mjs',b'// Next evaluator\n'); put(b2/'evaluator-contract.json',{'schemaVersion':1,'testNames':['contract']})
            put(second/'run.json',{'taskId':m2['taskId'],'baseCommit':newer})
            f2=FixtureFlow(second,Proxy(),repo); f2.dispatch('validate-change'); r2=read(second/'review-requirements-approval.json'); check('new baseline accepted without global override',r2['body']['validation']['baseCommit']==newer)
            put(second/'decision-requirements-approval.json',{'gate':'requirements-approval','choice':'approve','reviewSha256':r2['reviewSha256']})
            f2.dispatch('approve-requirements'); f2.dispatch('prepare-development'); check('new baseline and existing source bound',f2.development().stage.binding['baseCommit']==newer and f2.development().ready['seedHashes']['src/new.ts']==sha(b'// implementation\n'))
            atomic(second/'run.json',{'taskId':m2['taskId'],'baseCommit':base}); reject('run baseline tamper',lambda:FixtureFlow(second,Proxy(),repo).requirements())
    finally:
        ROOT,PINS,run_command=old_root,old_pins,real_run
        subprocess.run=real_subprocess_run; agent.runtime_check=real_runtime_check
    print(f'FLOW CLI INTEGRATION SELF-TEST PASSED ({passed}/{passed})')


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest='action',required=True)
    sub.add_parser('self-test'); sub.add_parser('integration-self-test'); sub.add_parser('list')
    q=sub.add_parser('start'); q.add_argument('--package',type=Path,required=True); q.add_argument('--stubs',type=Path,required=True); q.add_argument('--evaluator',type=Path,required=True); q.add_argument('--evaluator-contract',type=Path,required=True)
    for action in ('status','approve','reject','recover-format'):
        q=sub.add_parser(action); q.add_argument('run_id')
        if action=='approve': q.add_argument('--sha256',required=True)
    q=sub.add_parser('_step'); q.add_argument('directory',type=Path); q.add_argument('operation')
    a=p.parse_args()
    try:
        if a.action=='self-test': self_test(); return 0
        if a.action=='integration-self-test': integration_test(); return 0
        if a.action=='_step': return internal(a.directory,a.operation)
        ensure_root()
        if a.action=='list':
            rows=[]
            for d in sorted(RUNS.iterdir()):
                if not re.fullmatch('[0-9a-f]{12}',d.name): continue
                try: rows.append({'runId':d.name,**last(run_dir(d.name))})
                except (ValueError,OSError,KeyError) as e: rows.append({'runId':d.name,'status':'blocked','reason':str(e)})
            print(json.dumps(rows,indent=2)); return 0
        if a.action=='status':
            d=run_dir(a.run_id); return report(d,last(d))
        fd=locked(FLOW/'operator.lock')
        try:
            need(not any((d/'inflight.json').exists() for d in RUNS.iterdir() if d.is_dir()),'Unfinished operator invocation; inspect before continuing')
            if a.action=='start': return start(a.package,a.stubs,a.evaluator,a.evaluator_contract)
            if a.action=='recover-format': return recover(run_dir(a.run_id))
            return decide(run_dir(a.run_id),a.action,getattr(a,'sha256',None))
        finally: os.close(fd)
    except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError) as e:
        print(json.dumps({'status':'blocked','reason':str(e)[:1500]}),file=sys.stderr); return 1

if __name__=='__main__': raise SystemExit(main())
