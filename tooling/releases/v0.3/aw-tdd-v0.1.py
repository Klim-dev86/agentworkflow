#!/usr/bin/env python3
"""AgentWorkflow TDD gate v0.1. Trusted host adapter; tests run through aw-codex.
This classifies observed test results, not semantic coverage or adversarial tests.
Run only with the agent and dev server stopped, under the task's exclusive lease.
"""
import argparse
import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import tempfile
from pathlib import Path

MAX_REPORT = 8 * 1024 * 1024
PATH_RE = re.compile(r"src/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_.-]+\.test\.tsx?")
LAUNCHER_SHA = "4ebe1f38a1b3fee3c81a1a0d8442adf382b9c536a3c35cb86c09ea2108d2abd0"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def read_regular(path, limit=MAX_REPORT):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_size <= limit, "Invalid report file")
        data = f.read(limit + 1)
    require(len(data) <= limit, "Report exceeds size limit")
    return data


def read_json(path):
    return json.loads(read_regular(path), object_pairs_hook=unique)


def verdict(phase, status, reason, **extra):
    return {"schemaVersion": 1, "phase": phase, "status": status,
            "passed": status == ("EXPECTED_FAILURE" if phase == "red" else "PASSED"),
            "reason": reason, **extra}


def check_targets(work, tests):
    require(0 < len(tests) <= 32 and len(tests) == len(set(tests)), "Invalid test path list")
    for test in tests:
        require(PATH_RE.fullmatch(test) is not None, f"Invalid test path: {test}")
        require(not any(p in {".", ".."} for p in test.split("/")), "Unsafe test path")
    return {str(work / t) for t in tests}


def classify(phase, work, tests, rc, report, guard):
    """Strictly validate the observed Vitest 5.1.2 report contract."""
    def out(status, reason, **extra):
        return verdict(phase, status, reason, **extra)
    try:
        require(phase in {"red", "green"}, "Invalid phase")
        expected = check_targets(work, tests)
        require(type(rc) is int and rc in {0, 1}, "Unexpected process exit code")
        require(isinstance(report, dict) and isinstance(guard, dict), "Missing or invalid reports")
        require(guard.get("reason") in {"passed", "failed"}, "Run did not finish normally")
        errors = guard["unhandledErrors"]
        require(isinstance(errors, list), "Invalid unhandledErrors")
        if errors:
            return out("UNHANDLED_ERROR", "Reporter detected unhandled errors", errorCount=len(errors))
        suites = report["testResults"]
        require(isinstance(suites, list), "Invalid suite list")
        require(type(guard["moduleCount"]) is int and guard["moduleCount"] == len(suites), "Module count mismatch")
        require(all(isinstance(s, dict) for s in suites), "Invalid suite")
        names = [s["name"] for s in suites]
        require(all(isinstance(n, str) for n in names), "Invalid suite path")
        require(len(names) == len(set(names)) and set(names) == expected, "Unexpected or missing test files")
        counts = {k: report[k] for k in ("numTotalTests", "numPassedTests", "numFailedTests", "numPendingTests", "numTodoTests")}
        require(all(type(v) is int and v >= 0 for v in counts.values()), "Invalid test counts")
        require(type(report["success"]) is bool, "Invalid success flag")
        items = []
        for suite in suites:
            message = suite["message"]
            rows = suite["assertionResults"]
            require(isinstance(message, str) and isinstance(rows, list), "Invalid suite result")
            if message:
                if not rows and message.startswith("No test suite found in file "):
                    return out("NO_TESTS", "No test suite found")
                return out("COLLECTION_ERROR", "Suite-level error", detail=message[:500])
            require(suite["status"] in {"passed", "failed"}, "Unknown suite status")
            if not rows:
                return out("NO_TESTS", "Requested suite has no tests")
            seen = set()
            for row in rows:
                name, status, messages = row["fullName"], row["status"], row["failureMessages"]
                require(isinstance(name, str) and bool(name.strip()) and name not in seen, "Empty or duplicate test name")
                seen.add(name)
                require(status in {"passed", "failed", "skipped", "pending", "todo", "disabled"}, "Unknown test status")
                require(isinstance(messages, list) and all(isinstance(m, str) and bool(m.strip()) for m in messages), "Invalid failure messages")
                items.append((suite["name"], name, status, messages))
            if not any(r["status"] in {"skipped", "pending", "todo", "disabled"} for r in rows):
                require(suite["status"] == ("failed" if any(r["status"] == "failed" for r in rows) else "passed"), "Suite status mismatch")
        if any(s not in {"passed", "failed"} for _, _, s, _ in items) or counts["numPendingTests"] or counts["numTodoTests"]:
            return out("INCOMPLETE_TESTS", "Skipped, pending or todo tests")
        if not items:
            return out("NO_TESTS", "No tests executed")
        failed = [(p, n, m) for p, n, s, m in items if s == "failed"]
        require(counts["numTotalTests"] == len(items) and counts["numFailedTests"] == len(failed) and counts["numPassedTests"] == len(items) - len(failed), "Test count mismatch")
        require(all((bool(m) if s == "failed" else not m) for _, _, s, m in items), "Inconsistent failure messages")
        require(report["success"] == (not failed), "Success flag mismatch")
        require(guard["reason"] == ("failed" if failed else "passed"), "Run reason mismatch")
        require(rc == (1 if failed else 0), "Exit code mismatch")
        summary = {"testCount": len(items), "failedCount": len(failed), "testIds": [{"file": str(Path(p).relative_to(work)), "name": n} for p, n, _, _ in items]}
        if not failed:
            return out("UNEXPECTED_GREEN" if phase == "red" else "PASSED", "All requested tests passed", **summary)
        failures = [{"file": str(Path(p).relative_to(work)), "name": n, "message": m[0].splitlines()[0][:500]} for p, n, m in failed]
        # A conservative observed signature, not proof of expected business semantics.
        assertion_only = all(all(x.startswith("AssertionError:") for x in m) for _, _, m in failed)
        status = ("EXPECTED_FAILURE" if phase == "red" else "TEST_FAILURE") if assertion_only else "UNEXPECTED_FAILURE"
        return out(status, "Assertion failures only" if assertion_only else "Non-assertion test failure", failures=failures, **summary)
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        return out("INFRASTRUCTURE_ERROR", str(exc)[:500])


def classify_files(phase, work, tests, rc, report, guard):
    try:
        return classify(phase, work, tests, rc, read_json(report), read_json(guard))
    except (OSError, ValueError, UnicodeError) as exc:
        return verdict(phase, "INFRASTRUCTURE_ERROR", str(exc)[:500])


def run_gate(phase, work, tests):
    home = Path.home()
    launcher = home / ".agentworkflow/bin/aw-codex"
    require(hashlib.sha256(read_regular(launcher)).hexdigest() == LAUNCHER_SHA, "Unreviewed launcher version")
    require(work.is_absolute() and work.resolve(strict=True) == work, "Use canonical absolute worktree path")
    # The existing launcher additionally checks linked Git worktree membership.
    require(work.parent == home / "projects/agentworkflow/worktrees", "Expected project worktree")
    check_targets(work, tests)
    for name in tests:
        path = work / name
        require(path.resolve(strict=True) == path and path.is_file(), f"Invalid test file: {name}")
    root = home / ".agentworkflow/evidence"
    require(root.resolve(strict=True) == root and root.is_dir(), "Invalid evidence root")
    evidence = Path(tempfile.mkdtemp(prefix="tdd-gate-v01.", dir=root))
    with tempfile.TemporaryDirectory(prefix=".aw-tdd-", dir=work) as temp:
        directory = Path(temp)
        # mkdtemp is mode 0700, accessible to the same-UID sandbox process.
        rel = directory.relative_to(work).as_posix()
        report, guard = directory / "report.json", directory / "guard.json"
        (directory / "reporter.mjs").write_text('''import { writeFileSync } from 'node:fs'
export default class TddGuardReporter {
  onTestRunEnd(modules, unhandledErrors, reason) {
    writeFileSync(GUARD_PATH, JSON.stringify({
      reason, moduleCount: modules.length,
      unhandledErrors: unhandledErrors.map(error => ({ name: error.name, message: error.message })),
    }))
  }
}
'''.replace("GUARD_PATH", json.dumps(f"{rel}/guard.json")))
        command = [str(launcher), "probe", str(work), "./scripts/aw", "exec", "vitest", "run", *tests,
                   "--reporter=default", "--reporter=json", f"--reporter=./{rel}/reporter.mjs", f"--outputFile.json={rel}/report.json"]
        (evidence / "command.json").write_text(json.dumps(command, indent=2) + "\n")
        timed_out = False
        with (evidence / "stdout.log").open("xb") as stdout, (evidence / "stderr.log").open("xb") as stderr:
            process = subprocess.Popen(command, cwd=work, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, start_new_session=True)
            try:
                rc = process.wait(timeout=60)
            except subprocess.TimeoutExpired:
                timed_out = True
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                rc = process.wait()
        # Copy only regular reports, with no symlink ancestors. No execution here.
        try:
            require(directory.resolve(strict=True) == directory, "Report directory replaced")
            for path in (report, guard):
                if path.exists() or path.is_symlink():
                    (evidence / path.name).write_bytes(read_regular(path))
            result = (verdict(phase, "INFRASTRUCTURE_ERROR", "Test process timed out") if timed_out else
                      classify_files(phase, work, tests, rc, evidence / "report.json", evidence / "guard.json"))
        except (OSError, ValueError) as exc:
            result = verdict(phase, "INFRASTRUCTURE_ERROR", str(exc)[:500])
    result.update(exitCode=rc, evidence=str(evidence))
    if not result["passed"]:
        with (evidence / "stderr.log").open("rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - 2000))
            result["diagnostics"] = f.read(2000).decode("utf-8", "replace")
    (evidence / "verdict.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def self_test():
    import copy
    work = Path("/example/worktree")
    tests = ["src/domain/probe.test.ts"]
    def fixture(status="failed", message="AssertionError: expected before to be after"):
        failed = status == "failed"
        pending = status == "skipped"
        report = {"numTotalTests": 1, "numPassedTests": int(status == "passed"), "numFailedTests": int(failed), "numPendingTests": int(pending), "numTodoTests": 0, "success": not failed, "testResults": [{"name": str(work / tests[0]), "status": "failed" if failed else "passed", "message": "", "assertionResults": [{"fullName": "required value", "status": status, "failureMessages": [message] if failed else []}]}]}
        guard = {"reason": "failed" if failed else "passed", "moduleCount": 1, "unhandledErrors": []}
        return report, guard, int(failed)
    count = 0
    def check(label, expected, phase="red", fixture_data=None, mutate=None):
        nonlocal count
        report, guard, rc = copy.deepcopy(fixture_data or fixture())
        if mutate:
            mutate(report, guard)
        result = classify(phase, work, tests, rc, report, guard)
        assert result["status"] == expected, (label, result)
        assert result["passed"] == (expected == ("EXPECTED_FAILURE" if phase == "red" else "PASSED")), label
        count += 1
        print("PASS:", label)
    check("assertion RED", "EXPECTED_FAILURE")
    check("GREEN", "PASSED", "green", fixture("passed"))
    check("unexpected GREEN", "UNEXPECTED_GREEN", fixture_data=fixture("passed"))
    check("failed GREEN", "TEST_FAILURE", "green")
    check("runtime error", "UNEXPECTED_FAILURE", fixture_data=fixture(message="TypeError: runtime error"))
    check("skipped", "INCOMPLETE_TESTS", "green", fixture("skipped"))
    check("unhandled error despite passed report", "UNHANDLED_ERROR", "green", fixture("passed"), lambda r,g:g.update(unhandledErrors=[{"name":"Error"}]))
    check("collection error", "COLLECTION_ERROR", mutate=lambda r,g:r["testResults"][0].update(message="Cannot find module", assertionResults=[]))
    check("no tests", "NO_TESTS", mutate=lambda r,g:r["testResults"][0].update(message="No test suite found in file /example", assertionResults=[]))
    check("wrong file", "INFRASTRUCTURE_ERROR", mutate=lambda r,g:r["testResults"][0].update(name="/wrong"))
    check("module count mismatch", "INFRASTRUCTURE_ERROR", mutate=lambda r,g:g.update(moduleCount=2))
    check("test count mismatch", "INFRASTRUCTURE_ERROR", mutate=lambda r,g:r.update(numTotalTests=2))
    check("missing guard fields", "INFRASTRUCTURE_ERROR", mutate=lambda r,g:g.clear())
    check("inconsistent success", "INFRASTRUCTURE_ERROR", mutate=lambda r,g:r.update(success=True))
    check("inconsistent reason", "INFRASTRUCTURE_ERROR", mutate=lambda r,g:g.update(reason="passed"))
    check("interrupted run", "INFRASTRUCTURE_ERROR", mutate=lambda r,g:g.update(reason="interrupted"))
    check("unknown test status", "INFRASTRUCTURE_ERROR", mutate=lambda r,g:r["testResults"][0]["assertionResults"][0].update(status="unknown"))
    check("duplicate test name", "INFRASTRUCTURE_ERROR", mutate=lambda r,g:r["testResults"][0]["assertionResults"].append(r["testResults"][0]["assertionResults"][0]))
    check("mixed assertion and runtime errors", "UNEXPECTED_FAILURE", mutate=lambda r,g:r["testResults"][0]["assertionResults"][0]["failureMessages"].append("TypeError: error"))
    report, guard, rc = fixture()
    assert classify("red", work, tests, 0, report, guard)["status"] == "INFRASTRUCTURE_ERROR"
    print("PASS: exit code mismatch"); count += 1
    assert classify("red", work, tests, 124, report, guard)["status"] == "INFRASTRUCTURE_ERROR"
    print("PASS: unexpected exit code"); count += 1
    with tempfile.TemporaryDirectory() as temp:
        p = Path(temp) / "report.json"
        g = Path(temp) / "guard.json"
        assert classify_files("red", work, tests, 1, p, g)["status"] == "INFRASTRUCTURE_ERROR"
        print("PASS: missing reports"); count += 1
        p.write_text('{"success":true,"success":false}')
        g.write_text(json.dumps(guard))
        assert classify_files("red", work, tests, 1, p, g)["status"] == "INFRASTRUCTURE_ERROR"
        print("PASS: duplicate JSON key"); count += 1
    print(f"TDD GATE SELF-TEST PASSED ({count}/{count})")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("self-test")
    for cmd in ("classify", "run"):
        p = sub.add_parser(cmd)
        p.add_argument("--phase", required=True, choices=["red", "green"])
        p.add_argument("--worktree", required=True, type=Path)
        p.add_argument("--test", required=True, action="append")
        if cmd == "classify":
            p.add_argument("--exit-code", required=True, type=int)
            p.add_argument("--report", required=True, type=Path)
            p.add_argument("--guard", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "self-test":
        self_test()
        return 0
    try:
        result = (classify_files(args.phase, args.worktree, args.test, args.exit_code, args.report, args.guard)
                  if args.command == "classify" else run_gate(args.phase, args.worktree, args.test))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        result = verdict(args.phase, "INFRASTRUCTURE_ERROR", str(exc)[:500])
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
