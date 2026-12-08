#!/usr/bin/env python3
"""Read-only progress observer for AgentWorkflow v0.1/v0.2/v0.3; not a workflow engine.
Progress goes to stderr; original CLI stdout and exit code remain unchanged.
"""
import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

FLOW = Path.home() / '.agentworkflow/poc/flow'
CLI_PINS = {
    '957f24488239916a9e3af9b8c0dad0c9a94982f53536e7241bef87916744497c': 'aw-flow.py',
    '83c32e9a0c61191569eface4998ac24d48333c32645616204cd22fa80e96bc38': 'aw-flow-v0.2.py',
    '9dd251ad4c3645aaaee99572bdca07be9a45d9b26acd16887a36dd22984d85d4': 'aw-flow-v0.3.py',
}
MAX = 2 * 1024 * 1024
TERMINAL = {'paused', 'completed', 'failed', 'aborted'}


def clean(value, limit=200):
    return ''.join(' ' if unicodedata.category(c).startswith('C') else c for c in str(value))[:limit]


def open_read(path):
    # Evidence is outside the agent write region. Refuse symlinks and special files.
    if path.resolve(strict=True) != path:
        raise OSError('Unsafe evidence path')
    f = os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb')
    s = os.fstat(f.fileno())
    if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1:
        f.close()
        raise OSError('Unsafe evidence file')
    return f


def obj(path):
    try:
        with open_read(path) as f:
            data = f.read(MAX + 1)
        if len(data) > MAX:
            return None
        value = json.loads(data)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, UnicodeError, RuntimeError):
        return None  # partial receipt; try again on next tick


def children(path, pattern):
    return sorted(p for p in path.glob(pattern) if p.is_dir() and not p.is_symlink() and p.resolve() == p)


def run_dir(identifier):
    if not re.fullmatch('[0-9a-f]{12}', identifier):
        raise ValueError('Invalid run ID')
    d = FLOW / 'runs' / identifier
    if not d.is_dir() or d.resolve(strict=True) != d:
        raise ValueError('Unknown or unsafe run directory')
    return d


class Observer:
    def __init__(self, directory, emit=None, interval=5):
        self.d = directory
        self.emit = emit or (lambda text: print(text, file=sys.stderr, flush=True))
        self.start = time.monotonic()
        self.last = self.start
        self.interval = interval
        self.seen = set()
        self.offset = {}
        self.active = {}
        self.last_activity = 'waiting for workflow evidence'
        self.history = False

    def line(self, message):
        prefix='[history]' if self.history else f'[{time.monotonic()-self.start:6.1f}s]'
        self.emit(f'{prefix} {message}')
        self.last = time.monotonic()

    def once(self, key, message):
        if key not in self.seen:
            self.seen.add(key)
            self.last_activity = message
            self.line(message)

    def stages(self):
        paths = children(self.d/'steps', '*') + children(self.d/'sdd/development-steps', '*') + children(self.d/'sdd/formatting', '*')
        # Include subcommands recorded by run_command (baseline, quality, evaluator, etc.).
        for p in list(paths):
            paths.extend(q for q in children(p, '*') if (q/'command.json').is_file())
        return sorted(paths, key=lambda p: ((p/'started.json').stat().st_mtime_ns if (p/'started.json').exists() else (p/'command.json').stat().st_mtime_ns if (p/'command.json').exists() else p.stat().st_mtime_ns, str(p)))

    def stage(self, p):
        label = str(p.relative_to(self.d)).removeprefix('sdd/development-steps/').removeprefix('steps/').replace('sdd/formatting/','formatting/',1)
        if (p/'started.json').is_file() or (p/'command.json').is_file():
            self.once((p,'start'), f'START {label}')
            if (p,'end') not in self.seen:
                self.active[p] = label
        result = obj(p/'outcome.json')
        exit_record = obj(p/'exit.json')
        if result is not None or exit_record is not None:
            r = result if result is not None else exit_record
            rc = r.get('exitCode')
            status = r.get('status') or ('passed' if rc == 0 else 'failed' if rc is not None else 'receipt saved')
            message = f'END   {label}: {clean(status)}'
            if rc is not None:
                message += f' (exit {clean(rc)})'
            gate = r.get('gate')
            if isinstance(gate, dict):
                message += f'; {clean(gate.get("status"))}, tests={clean(gate.get("testCount"))}, failed={clean(gate.get("failedCount"))}'
            if isinstance(r.get('agent'),dict) and r['agent'].get('origin')=='recovered-artifact':
                message += '; imported from '+clean(r['agent'].get('sourceRunId'))+' (no LLM)'
            evaluator=r.get('evaluator')
            if isinstance(evaluator,dict) and evaluator.get('status')=='passed':
                message += '; independent tests='+clean(evaluator.get('testCount'))+' (identities verified)'
            if r.get('reason'):
                message += '; '+clean(r['reason'], 350)
            self.once((p,'end'),message)
            self.active.pop(p,None)

    def agent(self, p):
        label = p.parent.name
        try:
            with open_read(p) as f:
                f.seek(self.offset.get(p,0))
                for _ in range(100):
                    line = f.readline(256*1024)
                    if not line.endswith(b'\n'):
                        # Wait for complete lines; skip oversized lines by chunks.
                        if len(line) == 256*1024:
                            self.offset[p] = f.tell()
                        break
                    self.offset[p] = f.tell()
                    try:
                        e = json.loads(line)
                    except (ValueError, UnicodeError):
                        continue
                    if not isinstance(e,dict):
                        continue
                    typ = e.get('type')
                    item = e.get('item') or {}
                    if not isinstance(item,dict):
                        item = {}
                    if typ == 'turn.started':
                        self.line(f'AGENT {label}: turn started')
                    elif typ in ('item.started','item.completed') and item.get('type') == 'command_execution':
                        suffix = f' (exit {clean(item.get("exit_code"))})' if typ == 'item.completed' else ''
                        # Deliberately do not print raw commands, prompts or output.
                        self.line(f'AGENT {label}: command {typ.split(".")[-1]}{suffix}')
                    elif typ == 'item.completed' and item.get('type') in ('file_change','agent_message','mcp_tool_call'):
                        self.line(f'AGENT {label}: {clean(item.get("type"))} completed')
                    elif typ == 'turn.completed':
                        usage = e.get('usage') or {}
                        if isinstance(usage,dict):
                            self.line(f'AGENT {label}: turn completed; input={clean(usage.get("input_tokens"))}, cached={clean(usage.get("cached_input_tokens"))}, output={clean(usage.get("output_tokens"))}')
                    elif typ in ('turn.failed','error'):
                        self.line(f'AGENT {label}: {typ}; inspect saved evidence')
        except (OSError,ValueError,RuntimeError):
            pass
        result = obj(p.parent/'outcome.json')
        if result:
            self.once((p,'outcome'),f'AGENT {label}: {clean(result.get("status"))}')

    def tick(self, running=False):
        for p in self.stages():
            self.stage(p)
        for p in sorted(children(self.d/'sdd/stage-state','agent-*'), key=lambda p:p.stat().st_mtime_ns):
            self.agent(p/'events.jsonl')
        last = obj(self.d/'last.json') or {}
        outcome = last.get('outcome') or {}
        busy = (self.d/'inflight.json').exists()
        if (busy or running) and time.monotonic()-self.last >= self.interval:
            labels = ', '.join(self.active.values()) or 'waiting for next recorded step'
            self.line('RUNNING (heartbeat; not a success verdict): '+clean(labels,300))
        if not busy and not running and isinstance(outcome,dict) and outcome.get('status') in TERMINAL:
            key = ('state',outcome.get('status'),outcome.get('current_step_id'))
            self.once(key,f'STATE {clean(outcome.get("status"))}; step={clean(outcome.get("current_step_id"))}')
            return outcome.get('status')
        return None


def diagnose(directory):
    # Exact paths from Flow.execute('regression-eval'); never run project code.
    folder = directory/'steps/regression-eval'
    for name in ('quality','evaluator'):
        p = folder/name
        print(f'=== {name.upper()} ===')
        if not p.is_dir():
            print('No command evidence (not reached or interrupted)')
            continue
        print('Exit:', json.dumps(obj(p/'exit.json'),ensure_ascii=False))
        for log in ('stdout.log','stderr.log'):
            try:
                with open_read(p/log) as f:
                    f.seek(max(0,os.fstat(f.fileno()).st_size-12000))
                    data=f.read(12000).decode('utf-8','replace')
                print(f'--- {log} (tail) ---')
                for line in data.splitlines():
                    print(clean(line,1000))
            except OSError:
                print(f'{log}: unavailable')
    print('=== RUNNER OUTCOME ===')
    last=obj(directory/'last.json') or {}
    print(json.dumps(last.get('outcome'),ensure_ascii=False,indent=2))


def approval_preview(directory,status):
    if status.get('runId')!=directory.name or status.get('status')!='paused':
        raise ValueError('Expected paused run')
    gate=status.get('currentStep')
    if gate not in ('requirements-approval','executable-review','final-acceptance'):
        raise ValueError('Unknown approval gate')
    record=obj(directory/('review-'+gate+'.json'))
    if not record or record.get('gate')!=gate:
        raise ValueError('Missing review record')
    expected=record.get('reviewSha256')
    if not isinstance(expected,str) or not re.fullmatch('[0-9a-f]{64}',expected) or expected!=status.get('reviewSha256'):
        raise ValueError('Review digest mismatch')
    canonical=(json.dumps({'gate':gate,'body':record['body']},sort_keys=True,indent=2,ensure_ascii=False)+'\n').encode()
    if hashlib.sha256(canonical).hexdigest()!=expected:
        raise ValueError('Review record integrity mismatch')
    return record


def interactive_digest(cli,directory):
    if not sys.stdin.isatty():
        raise ValueError('Interactive approval requires a terminal; otherwise pass --sha256 explicitly')
    status=json.loads(subprocess.check_output(['/usr/bin/python3',str(cli),'status',directory.name],stdin=subprocess.DEVNULL,timeout=30))
    record=approval_preview(directory,status)
    gate=record['gate']
    print('\n=== REVIEW RECORD ===',file=sys.stderr)
    print(json.dumps(record,indent=2,ensure_ascii=True),file=sys.stderr)
    print('Review file: '+str(directory/('review-'+gate+'.json')),file=sys.stderr)
    print('Review the referenced source, requirements and evidence before authorizing.',file=sys.stderr)
    prompt={'requirements-approval':'Start approved development', 'executable-review':'Authorize trusted host execution', 'final-acceptance':'Accept and integrate into local main'}[gate]
    print(prompt+'? [type APPROVE]: ',end='',file=sys.stderr,flush=True)
    if sys.stdin.readline().strip()!='APPROVE':
        print('Not authorized; workflow remains paused.',file=sys.stderr)
        return None
    # The pinned CLI recomputes the record and checks this exact digest under lock.
    return record['reviewSha256']


def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        d=Path(tmp).resolve(); messages=[]
        o=Observer(d,messages.append,0)
        def write(p,value):
            p.parent.mkdir(parents=True,exist_ok=True); p.write_text(json.dumps(value))
        p=d/'steps/prepare-development'; write(p/'started.json',{})
        write(d/'inflight.json',{}); o.tick(); o.tick()
        assert sum('START prepare-development' in s for s in messages)==1
        assert any('heartbeat' in s for s in messages)
        write(p/'outcome.json',{'status':'passed'}); o.tick()
        assert sum('END   prepare-development' in s for s in messages)==1
        a=d/'sdd/stage-state/agent-tests-01/events.jsonl'; a.parent.mkdir(parents=True)
        a.write_text('{"type":"turn.started"}\n{"type":"turn.comp')
        o.tick(); assert sum('turn started' in s for s in messages)==1
        with a.open('a') as f: f.write('leted","usage":{"input_tokens":100,"cached_input_tokens":80,"output_tokens":5}}\n')
        o.tick(); o.tick(); assert sum('turn completed' in s for s in messages)==1
        assert any('cached=80' in s for s in messages)
        write(d/'last.json',{'outcome':{'status':'paused','current_step_id':'executable-review'}})
        assert o.tick() is None
        (d/'inflight.json').unlink(); assert o.tick(running=True) is None
        assert o.tick()=='paused'
        q=d/'steps/regression-eval/quality'; write(q/'command.json',[]); write(q/'exit.json',{'exitCode':1})
        o.tick(); assert any('regression-eval/quality: failed (exit 1)' in s for s in messages)
        o.history=True; o.line('saved snapshot'); assert messages[-1].startswith('[history]'); o.history=False
        fmt=d/'sdd/formatting/import-tests-01'; write(fmt/'started.json',{}); write(fmt/'outcome.json',{'status':'passed'}); o.tick()
        assert any('formatting/import-tests-01: passed' in s for s in messages)
        assert '\x1b' not in clean('x\x1b[31m')
        link=d/'bad.json'; link.symlink_to(d/'last.json'); assert obj(link) is None
        q=d/'steps/regression-eval'; write(q/'started.json',{}); write(q/'outcome.json',{'status':'passed','evaluator':{'status':'passed','testCount':12}}); o.tick()
        assert any('independent tests=12 (identities verified)' in m for m in messages)
        body={'example':'review'}; gate='executable-review'
        digest=hashlib.sha256((json.dumps({'gate':gate,'body':body},sort_keys=True,indent=2,ensure_ascii=False)+'\n').encode()).hexdigest()
        record={'gate':gate,'body':body,'reviewSha256':digest}; status={'runId':d.name,'status':'paused','currentStep':gate,'reviewSha256':digest}
        path=d/('review-'+gate+'.json'); write(path,record)
        assert approval_preview(d,status)==record
        for bad in ({**status,'reviewSha256':'0'*64},{**status,'status':'completed'},{**status,'currentStep':'wrong'}):
            try: approval_preview(d,bad)
            except ValueError: pass
            else: raise AssertionError('Accepted invalid approval preview')
        write(path,{**record,'body':{'changed':True}})
        try: approval_preview(d,status)
        except ValueError: pass
        else: raise AssertionError('Accepted changed review record')
    print('LIVE OBSERVER SELF-TEST: PASS (deduplication, heartbeat, partial JSONL, usage, active checkpoint, failed exit, control characters, symlink rejection, history labeling, formatting receipts, strict evaluator count, approval preview)')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='action',required=True)
    sub.add_parser('self-test')
    for action in ('watch','diagnose','approve'):
        q=sub.add_parser(action); q.add_argument('run_id')
        if action=='approve': q.add_argument('--sha256')
    a=p.parse_args()
    if a.action=='self-test': self_test(); return 0
    d=run_dir(a.run_id)
    if a.action=='diagnose': diagnose(d); return 0
    o=Observer(d)
    # History is grouped by receipt/log source, not a reconstruction of event time.
    o.history=True
    o.line('Saved evidence snapshot (grouped; original event times unavailable)')
    status=o.tick()
    o.history=False
    if a.action=='watch':
        if status is not None: return 0
        while o.tick() is None: time.sleep(0.5)
        return 0
    meta=obj(d/'run.json') or {}; expected=meta.get('cliSha256')
    if expected not in CLI_PINS: raise ValueError('Unknown CLI version for run')
    cli=FLOW/CLI_PINS[expected]
    with open_read(cli) as f:
        if hashlib.sha256(f.read(MAX+1)).hexdigest()!=expected:
            raise ValueError('Unexpected CLI version; observer not launching workflow')
    # Explicit operator approval, delegated unchanged to the original CLI.
    digest=a.sha256 if a.sha256 is not None else interactive_digest(cli,d)
    if digest is None: return 0
    o.line('CLI approval invoked; waiting for recorded stages')
    proc=subprocess.Popen(['/usr/bin/python3',str(cli),'approve',a.run_id,'--sha256',digest])
    while proc.poll() is None:
        try: o.tick(running=True)
        except (OSError,ValueError,RuntimeError) as e: o.line('Observer warning: '+clean(e))
        time.sleep(0.5)
    try: o.tick()
    except (OSError,ValueError,RuntimeError) as e: o.line('Observer warning: '+clean(e))
    return proc.returncode if proc.returncode>=0 else 128-proc.returncode


if __name__=='__main__':
    try: raise SystemExit(main())
    except KeyboardInterrupt:
        print('Observer interrupted. Check workflow status before any new operation.',file=sys.stderr)
        raise SystemExit(130)
    except (OSError,ValueError,RuntimeError) as e:
        print('Observer: '+clean(e,500),file=sys.stderr)
        raise SystemExit(1)
