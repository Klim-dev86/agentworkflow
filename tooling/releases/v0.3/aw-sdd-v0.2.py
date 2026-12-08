#!/usr/bin/env python3
"""AgentWorkflow SDD adapter v0.2 (trusted host only; no integration)."""
import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

FILES = {"proposal.md", "plan.md", "acceptance.md", "spec.patch", "manifest.json"}
KEYS = {"schemaVersion", "taskId", "baseCommit", "specFiles", "implementationFiles", "testFiles", "agent", "limits"}
MAX_SIZE = 256 * 1024
PATH_RE = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*")


class Invalid(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def git(repo, *args, data=None, extra_env=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    env.update(extra_env or {})
    result = subprocess.run(
        ["/usr/bin/git", "--no-optional-locks", "-C", str(repo), "-c", "core.hooksPath=/dev/null", *args],
        input=data, capture_output=True, env=env, timeout=30,
    )
    if result.returncode:
        raise Invalid(f"Git {args[0]} failed: {result.stderr.decode('utf-8', 'replace')[:1000]}")
    return result.stdout


def read_package(package):
    require(package.is_dir() and not package.is_symlink(), "Package must be a regular directory")
    require({p.name for p in package.iterdir()} == FILES, "Unexpected or missing package files")
    result = {}
    for name in sorted(FILES):
        path = package / name
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            info = os.fstat(f.fileno())
            require(stat.S_ISREG(info.st_mode), f"Not a regular file: {name}")
            require(0 < info.st_size <= MAX_SIZE, f"Invalid file size: {name}")
            data = f.read(MAX_SIZE + 1)
        require(0 < len(data) <= MAX_SIZE and b"\x00" not in data, f"Invalid content: {name}")
        require(bool(data.decode("utf-8").strip()), f"Empty file: {name}")
        result[name] = data
    return result


def paths(value, prefix, suffix):
    require(isinstance(value, list) and 0 < len(value) <= 32, "Expected 1–32 paths")
    for path in value:
        require(isinstance(path, str) and len(path) <= 240, "Invalid path")
        parts = path.split("/")
        require(all(PATH_RE.fullmatch(p) for p in parts), f"Unsafe path: {path}")
        require(path.startswith(prefix) and path.endswith(suffix), f"Unauthorized path: {path}")
    require(len(set(value)) == len(value), "Duplicate paths")
    return set(value)


def validate(repo, package):
    repo = repo.resolve(strict=True)
    files = read_package(package)
    m = json.loads(files["manifest.json"], object_pairs_hook=unique_object)
    require(isinstance(m, dict) and set(m) == KEYS, "Unexpected manifest fields")
    require(type(m["schemaVersion"]) is int and m["schemaVersion"] == 1, "Unsupported schema version")
    require(isinstance(m["taskId"], str) and re.fullmatch(r"[0-9]{3}-[a-z0-9]+(?:-[a-z0-9]+)*", m["taskId"]) and len(m["taskId"]) <= 80, "Invalid task ID")
    base = m["baseCommit"]
    require(isinstance(base, str) and re.fullmatch(r"[0-9a-f]{40}", base), "Expected full SHA-1 base commit")
    require(git(repo, "rev-parse", "--show-toplevel").decode().strip() == str(repo), "Expected repository root")
    require(git(repo, "branch", "--show-current").strip() == b"main", "Expected main checkout")
    require(git(repo, "rev-parse", "HEAD").decode().strip() == base, "Stale base commit")
    require(not git(repo, "status", "--porcelain", "--untracked-files=all"), "Main must be clean")
    specs = paths(m["specFiles"], "specs/", ".md")
    impl = paths(m["implementationFiles"], "src/", (".ts", ".tsx"))
    tests = paths(m["testFiles"], "src/", (".test.ts", ".test.tsx"))
    require(not impl & tests and not any(p.endswith((".test.ts", ".test.tsx")) for p in impl), "Implementation/test scope overlap")
    require(m["agent"] == {"model": "gpt-6.2-sol", "reasoningEffort": "low"}, "Unsupported agent configuration")
    limits = m["limits"]
    require(isinstance(limits, dict) and set(limits) == {"implementationAttempts", "agentTimeoutSeconds"}, "Invalid limits")
    require(type(limits["implementationAttempts"]) is int and 1 <= limits["implementationAttempts"] <= 2, "Invalid attempt limit")
    require(type(limits["agentTimeoutSeconds"]) is int and 1 <= limits["agentTimeoutSeconds"] <= 300, "Invalid timeout")

    # Use a private index AND object store, with the original objects as read-only inputs.
    objects = git(repo, "rev-parse", "--path-format=absolute", "--git-path", "objects").decode().strip()
    require(":" not in objects and "\n" not in objects, "Unsupported Git object path")
    postimages = {}
    with tempfile.TemporaryDirectory(prefix="aw-sdd-") as temp:
        scratch = Path(temp)
        (scratch / "objects").mkdir()
        env = {"GIT_INDEX_FILE": str(scratch / "index"), "GIT_OBJECT_DIRECTORY": str(scratch / "objects"), "GIT_ALTERNATE_OBJECT_DIRECTORIES": objects}
        git(repo, "read-tree", base, extra_env=env)
        git(repo, "apply", "--cached", "--check", "--whitespace=error", "-", data=files["spec.patch"], extra_env=env)
        git(repo, "apply", "--cached", "--whitespace=error", "-", data=files["spec.patch"], extra_env=env)
        diff = git(repo, "diff", "--cached", "--name-status", "--no-renames", "-z", base, "--", extra_env=env)
        records = diff.decode("utf-8").split("\x00")[:-1]
        require(len(records) % 2 == 0, "Invalid diff records")
        changes = dict((records[i+1], records[i]) for i in range(0, len(records), 2))
        require(set(changes) == specs, "Patch changes do not match approved spec paths")
        for path, status in sorted(changes.items()):
            require(status in {"A", "M"}, f"Unsupported spec change: {status} {path}")
            entry = git(repo, "ls-files", "--stage", "-z", "--", path, extra_env=env)
            require(entry.startswith(b"100644 ") and entry.count(b"\x00") == 1, f"Spec must be a regular non-executable file: {path}")
            after = git(repo, "show", f":{path}", extra_env=env)
            require(0 < len(after) <= MAX_SIZE and b"\x00" not in after and bool(after.decode("utf-8").strip()), f"Invalid spec postimage: {path}")
            before = None
            if status == "M":
                original = git(repo, "ls-tree", "-z", base, "--", path)
                require(original.startswith(b"100644 blob "), f"Invalid spec preimage: {path}")
                before = digest(git(repo, "show", f"{base}:{path}"))
            postimages[path] = {"operation": status, "beforeSha256": before, "afterSha256": digest(after)}

    hashes = {name: digest(data) for name, data in files.items()}
    return {"schemaVersion": 1, "status": "valid", "taskId": m["taskId"], "baseCommit": base,
            "packageSha256": digest(json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()),
            "fileHashes": hashes, "specChanges": postimages}


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()


def write_new(path, data):
    with path.open("xb") as f:
        f.write(data)


def read_json(path):
    require(path.is_file() and not path.is_symlink(), f"Missing or unsafe receipt: {path.name}")
    return json.loads(path.read_bytes(), object_pairs_hook=unique_object)


def safe_path(root, relative):
    path = root
    for part in relative.split("/"):
        path = path / part
        require(not path.is_symlink(), f"Symlink in path: {relative}")
    return path


def protected_location(repo, run):
    # The caller supplies a trusted, owner-controlled run directory.
    # Reject any location inside a registered worktree, including main.
    require(run.is_absolute() and run == run.resolve(), "Use absolute canonical run directory (no symlinks or '..')")
    roots = [Path(row[9:].decode()).resolve() for row in
             git(repo, "worktree", "list", "--porcelain", "-z").split(b"\0")
             if row.startswith(b"worktree ")]
    require(bool(roots), "Cannot determine registered worktrees")
    common = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip()).resolve()
    require(not any(run.is_relative_to(p) for p in [*roots, common]), "Run directory must be outside worktrees and Git metadata")


def approve(repo, package, run, expected):
    repo = repo.resolve(strict=True)
    protected_location(repo, run)
    require(not run.exists(), "Approval directory already exists")
    # Copy exactly once, then validate the exact protected bytes.
    files = read_package(package)
    run.mkdir(mode=0o700)
    approved = run / "approved"
    approved.mkdir(mode=0o700)
    for name, data in files.items():
        write_new(approved / name, data)
    validated = validate(repo, approved)
    require(validated["packageSha256"] == expected, "Package differs from reviewed digest")
    receipt = {"kind": "specification-approval", "repo": str(repo), "validation": validated}
    write_new(run / "spec-approval.json", json_bytes(receipt))
    return {**validated, "status": "approved"}


def load_approved(repo, run):
    repo = repo.resolve(strict=True)
    protected_location(repo, run)
    receipt = read_json(run / "spec-approval.json")
    require(receipt.get("kind") == "specification-approval" and receipt.get("repo") == str(repo), "Approval repository mismatch")
    approved = run / "approved"
    validated = validate(repo, approved)
    require(receipt.get("validation") == validated, "Approved package or baseline changed")
    files = read_package(approved)
    return validated, files, json.loads(files["manifest.json"])


def changed_paths(work):
    require(not git(work, "diff", "--cached", "--name-only", "-z", "HEAD", "--"), "Staged changes are not allowed")
    def decode(data):
        return {p.decode("utf-8") for p in data.split(b"\0") if p}
    return (decode(git(work, "diff", "--name-only", "--no-renames", "-z", "HEAD", "--")) |
            decode(git(work, "ls-files", "--others", "--exclude-standard", "-z")))


def check_worktree(repo, work, base):
    work = work.resolve(strict=True)
    require(work != repo.resolve(), "Expected linked worktree, not main")
    require(git(work, "rev-parse", "--show-toplevel").decode().strip() == str(work), "Expected worktree root")
    def common(p):
        return git(p, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    require(common(work) == common(repo), "Worktree repository mismatch")
    require(git(work, "rev-parse", "HEAD").decode().strip() == base, "Worktree baseline changed")
    branch = git(work, "branch", "--show-current").decode().strip()
    require(bool(branch) and branch != "main", "Expected named task branch")
    return work, branch


def source_hashes(work, names):
    result = {}
    for name in sorted(names):
        path = safe_path(work, name)
        require(path.is_file(), f"Deleted or nonregular source: {name}")
        info = path.stat()
        require(stat.S_ISREG(info.st_mode) and not info.st_mode & 0o111 and info.st_nlink == 1, f"Unsafe source file: {name}")
        require(info.st_size <= MAX_SIZE, f"Source too large: {name}")
        result[name] = digest(path.read_bytes())
    return result


def review(repo, work, run):
    validated, files, manifest = load_approved(repo, run)
    work, branch = check_worktree(repo, work, validated["baseCommit"])
    active = f"changes/active/{validated['taskId']}"
    archive = f"changes/archive/{validated['taskId']}"
    require(not safe_path(work, archive).exists(), "Archive already exists")
    require(read_package(safe_path(work, active)) == files, "Active package differs from approval")
    active_paths = {f"{active}/{name}" for name in FILES}
    changes = changed_paths(work)
    allowed = set(manifest["implementationFiles"] + manifest["testFiles"])
    code = changes - active_paths
    require(active_paths <= changes and code <= allowed, "Unexpected changed paths or missing active package")
    require(code & set(manifest["implementationFiles"]) and code & set(manifest["testFiles"]), "Expected both implementation and test changes")
    # Detect untracked ignored files at declared paths too.
    for name in allowed - code:
        path = safe_path(work, name)
        if path.exists():
            original = git(work, "ls-tree", "-z", validated["baseCommit"], "--", name)
            require(original.startswith(b"100644 blob "), f"Unexpected ignored or nonregular source: {name}")
            require(source_hashes(work, {name})[name] == digest(git(work, "show", f"{validated['baseCommit']}:{name}")), f"Unreported source change: {name}")
    candidate = {"taskId": validated["taskId"], "baseCommit": validated["baseCommit"],
                 "packageSha256": validated["packageSha256"], "worktree": str(work),
                 "branch": branch, "sourceHashes": source_hashes(work, code)}
    return {"status": "reviewable", "candidate": candidate, "reviewSha256": digest(json_bytes(candidate))}


def accept(repo, work, run, expected):
    current = review(repo, work, run)
    require(current["reviewSha256"] == expected, "Implementation differs from reviewed digest")
    write_new(run / "acceptance.json", json_bytes({"kind": "implementation-acceptance", "review": current}))
    return {**current, "status": "accepted"}


def sync(repo, work, run):
    current = review(repo, work, run)
    receipt = read_json(run / "acceptance.json")
    require(receipt == {"kind": "implementation-acceptance", "review": current}, "Implementation acceptance mismatch")
    validated, files, _ = load_approved(repo, run)
    work = work.resolve(strict=True)
    active = f"changes/active/{validated['taskId']}"
    archive = f"changes/archive/{validated['taskId']}"
    src = safe_path(work, active)
    dst = safe_path(work, archive)
    require(not dst.exists(), "Archive already exists")
    for name, entry in validated["specChanges"].items():
        path = safe_path(work, name)
        if entry["operation"] == "A":
            require(not path.exists(), f"Spec already exists: {name}")
        else:
            require(path.is_file() and path.stat().st_nlink == 1 and not path.stat().st_mode & 0o111
                    and digest(path.read_bytes()) == entry["beforeSha256"], f"Spec preimage mismatch: {name}")
    git(work, "apply", "--check", "--whitespace=error", "-", data=files["spec.patch"])
    # Once mutation starts, interruption requires manual recovery. Never retry blindly.
    write_new(run / "sync-started.json", json_bytes({"reviewSha256": current["reviewSha256"]}))
    git(work, "apply", "--whitespace=error", "-", data=files["spec.patch"])
    dst.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dst)
    require(read_package(dst) == files, "Archive integrity failure")
    for name, entry in validated["specChanges"].items():
        path = safe_path(work, name)
        require(path.is_file() and path.stat().st_nlink == 1 and not path.stat().st_mode & 0o111
                and digest(path.read_bytes()) == entry["afterSha256"], f"Spec postimage mismatch: {name}")
    hashes = current["candidate"]["sourceHashes"]
    require(source_hashes(work, hashes) == hashes, "Implementation changed during sync")
    require(changed_paths(work) == set(hashes) | set(validated["specChanges"]) | {f"{archive}/{n}" for n in FILES}, "Unexpected final scope")
    require(not src.exists(), "Active package was not archived")
    outcome = {"status": "synchronized", "taskId": validated["taskId"], "reviewSha256": current["reviewSha256"],
               "packageSha256": validated["packageSha256"], "archive": archive, "specChanges": validated["specChanges"]}
    write_new(run / "sync-completed.json", json_bytes(outcome))
    return outcome


def self_test():
    with tempfile.TemporaryDirectory(prefix="aw-sdd-test-") as temp:
        root = Path(temp)
        repo = root / "repo"
        repo.mkdir()
        git(repo, "init", "-q", "--initial-branch=main", "--template=")
        (repo / "specs/domain").mkdir(parents=True)
        (repo / "specs/domain/task.md").write_text("# Task\n")
        git(repo, "add", "--", "specs")
        git(repo, "-c", "user.name=SDD Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture")
        base = git(repo, "rev-parse", "HEAD").decode().strip()
        patch = "diff --git a/specs/domain/new.md b/specs/domain/new.md\nnew file mode 100644\n--- /dev/null\n+++ b/specs/domain/new.md\n@@ -0,0 +1 @@\n+# New spec\n"
        manifest = {"schemaVersion": 1, "taskId": "999-fixture", "baseCommit": base,
                    "specFiles": ["specs/domain/new.md"], "implementationFiles": ["src/domain/new.ts"],
                    "testFiles": ["src/domain/new.test.ts"], "agent": {"model": "gpt-6.2-sol", "reasoningEffort": "low"},
                    "limits": {"implementationAttempts": 2, "agentTimeoutSeconds": 300}}
        def fixture(name, update=None, text=patch):
            p = root / name
            p.mkdir()
            for f in ("proposal.md", "plan.md", "acceptance.md"):
                (p / f).write_text("# Fixture\n")
            (p / "manifest.json").write_text(json.dumps({**manifest, **(update or {})}))
            (p / "spec.patch").write_text(text)
            return p
        def snapshot():
            return (git(repo, "rev-parse", "HEAD"), git(repo, "status", "--porcelain"),
                    digest((repo / ".git/index").read_bytes()),
                    sorted(str(p.relative_to(repo)) for p in (repo / ".git/objects").rglob("*") if p.is_file()))
        before = snapshot()
        valid = fixture("valid")
        first = validate(repo, valid)
        require(first["specChanges"]["specs/domain/new.md"]["afterSha256"] == digest(b"# New spec\n"), "Unexpected postimage")
        require(first == validate(repo, valid), "Nondeterministic output")
        print("PASS: valid addition and repeatable digest")
        (valid / "plan.md").write_text("# Revised plan\n")
        require(first["packageSha256"] != validate(repo, valid)["packageSha256"], "Digest did not change")
        print("PASS: content change affects digest")
        edit = "diff --git a/specs/domain/task.md b/specs/domain/task.md\n--- a/specs/domain/task.md\n+++ b/specs/domain/task.md\n@@ -1 +1 @@\n-# Task\n+# Updated task\n"
        edited = validate(repo, fixture("edit", {"specFiles": ["specs/domain/task.md"]}, edit))
        require(edited["specChanges"]["specs/domain/task.md"]["beforeSha256"] == digest(b"# Task\n"), "Wrong preimage")
        print("PASS: existing spec modification")
        bad = {
            "stale-base": fixture("stale", {"baseCommit": "0" * 40}),
            "outside-scope": fixture("outside", text=patch.replace("specs/domain/new.md", "docs/new.md")),
            "path-traversal": fixture("traversal", {"specFiles": ["specs/../new.md"]}),
            "overlapping-scope": fixture("overlap", {"implementationFiles": manifest["testFiles"]}),
            "invalid-patch": fixture("invalid", text="not a patch\n"),
            "symlink-mode": fixture("symlink-mode", text=patch.replace("100644", "120000")),
            "executable-mode": fixture("executable-mode", text=patch.replace("100644", "100755")),
            "retry-limit": fixture("retry", {"limits": {"implementationAttempts": 3, "agentTimeoutSeconds": 300}}),
            "extra-file": fixture("extra"),
            "symlink-file": fixture("symlink-file"),
            "duplicate-json-key": fixture("duplicate-json"),
        }
        (bad["extra-file"] / "extra.txt").write_text("unexpected")
        link = bad["symlink-file"] / "plan.md"
        link.unlink()
        link.symlink_to(valid / "plan.md")
        (bad["duplicate-json-key"] / "manifest.json").write_text('{"schemaVersion":1,"schemaVersion":1}')
        for name, pkg in bad.items():
            try:
                validate(repo, pkg)
            except (Invalid, OSError, UnicodeError, json.JSONDecodeError):
                print(f"PASS: rejected {name}")
            else:
                raise Invalid(f"Invalid fixture accepted: {name}")
        require(before == snapshot(), "Validation changed repository index, HEAD, status or object files")
        print("PASS: repository unchanged (HEAD, index, status, objects)")
        print("SDD VALIDATOR SELF-TEST PASSED")


def lifecycle_test():
    with tempfile.TemporaryDirectory(prefix="aw-sdd-lifecycle-") as temp:
        root = Path(temp).resolve()
        repo = root / "main"
        repo.mkdir()
        git(repo, "init", "-q", "--initial-branch=main", "--template=")
        (repo / "specs").mkdir()
        (repo / "specs/task.md").write_bytes(b"# Task\n")
        (repo / "src").mkdir()
        (repo / "src/old.ts").write_bytes(b"export const old = 1;\n")
        git(repo, "add", "--", ".")
        def commit(message):
            git(repo, "-c", "user.name=SDD Test", "-c", "user.email=test@example.invalid", "commit", "-qm", message)
        commit("baseline")
        base = git(repo, "rev-parse", "HEAD").decode().strip()
        package = root / "package"
        package.mkdir()
        manifest = {"schemaVersion": 1, "taskId": "999-fixture", "baseCommit": base,
                    "specFiles": ["specs/new.md", "specs/task.md"], "implementationFiles": ["src/new.ts"],
                    "testFiles": ["src/new.test.ts"], "agent": {"model": "gpt-6.2-sol", "reasoningEffort": "low"},
                    "limits": {"implementationAttempts": 2, "agentTimeoutSeconds": 300}}
        for name in ("proposal.md", "plan.md", "acceptance.md"):
            (package / name).write_bytes(b"# Fixture\n")
        (package / "manifest.json").write_bytes(json_bytes(manifest))
        (package / "spec.patch").write_bytes(b"diff --git a/specs/new.md b/specs/new.md\nnew file mode 100644\n--- /dev/null\n+++ b/specs/new.md\n@@ -0,0 +1 @@\n+# New\ndiff --git a/specs/task.md b/specs/task.md\n--- a/specs/task.md\n+++ b/specs/task.md\n@@ -1 +1 @@\n-# Task\n+# Updated task\n")
        work = root / "feature"
        git(repo, "worktree", "add", "-qb", "feature", str(work))
        run = root / "run"
        expected = validate(repo, package)["packageSha256"]
        def reject(label, operation):
            try:
                operation()
            except Invalid:
                print(f"PASS: rejected {label}")
            else:
                raise Invalid(f"Invalid lifecycle operation accepted: {label}")
        reject("relative-run-directory", lambda: approve(repo, package, Path("relative-run"), expected))
        reject("approval-inside-worktree", lambda: approve(repo, package, work / "run", expected))
        reject("wrong-package-digest", lambda: approve(repo, package, root / "wrong", "0" * 64))
        require(not (root / "wrong/spec-approval.json").exists(), "Wrong digest approved")
        require(approve(repo, package, run, expected)["status"] == "approved", "Approval failed")
        print("PASS: protected approval snapshot")
        reject("duplicate-approval", lambda: approve(repo, package, run, expected))
        active = work / "changes/active/999-fixture"
        active.mkdir(parents=True)
        for name, data in read_package(package).items():
            (active / name).write_bytes(data)
        code = work / "src/new.ts"
        test = work / "src/new.test.ts"
        code.write_bytes(b"export const value = 2;\n")
        test.write_bytes(b"// behavioural test fixture\n")
        reject("main-as-worktree", lambda: review(repo, repo, run))
        reject("sync-without-acceptance", lambda: sync(repo, work, run))
        require(not (work / "specs/new.md").exists(), "Spec changed before acceptance")
        (active / "plan.md").write_bytes(b"# Changed\n")
        reject("active-package-tampering", lambda: review(repo, work, run))
        (active / "plan.md").write_bytes(b"# Fixture\n")
        (run / "approved/plan.md").write_bytes(b"# Changed\n")
        reject("protected-package-tampering", lambda: review(repo, work, run))
        (run / "approved/plan.md").write_bytes(b"# Fixture\n")
        extra = work / "extra.txt"
        extra.write_text("unexpected")
        reject("outside-implementation-scope", lambda: review(repo, work, run))
        extra.unlink()
        git(work, "add", "--", "src/new.ts")
        reject("staged-changes", lambda: review(repo, work, run))
        git(work, "reset", "-q", "HEAD", "--", "src/new.ts")
        initial = review(repo, work, run)
        require(initial == review(repo, work, run), "Review not deterministic")
        print("PASS: deterministic review fingerprint")
        reject("wrong-review-digest", lambda: accept(repo, work, run, "0" * 64))
        accept(repo, work, run, initial["reviewSha256"])
        print("PASS: implementation acceptance recorded")
        original = code.read_bytes()
        code.write_bytes(b"export const value = 3;\n")
        reject("post-acceptance-code-change", lambda: sync(repo, work, run))
        code.write_bytes(original)
        original_test = test.read_bytes()
        test.write_bytes(b"// weakened test\n")
        reject("post-acceptance-test-change", lambda: sync(repo, work, run))
        test.write_bytes(original_test)
        (work / "specs/task.md").write_bytes(b"# Conflict\n")
        reject("specification-conflict", lambda: sync(repo, work, run))
        (work / "specs/task.md").write_bytes(b"# Task\n")
        (repo / "unrelated.md").write_text("# New baseline\n")
        git(repo, "add", "--", "unrelated.md")
        commit("advance main")
        reject("main-advanced", lambda: sync(repo, work, run))
        git(repo, "reset", "--hard", base)
        require(not (run / "sync-started.json").exists(), "Rejected preflight mutated sync state")
        require(sync(repo, work, run)["status"] == "synchronized", "Sync failed")
        require((work / "specs/new.md").read_bytes() == b"# New\n" and (work / "specs/task.md").read_bytes() == b"# Updated task\n", "Wrong spec postimages")
        require(read_package(work / "changes/archive/999-fixture") == read_package(package), "Archive mismatch")
        require(not active.exists() and not git(repo, "status", "--porcelain") and git(repo, "rev-parse", "HEAD").decode().strip() == base, "Main or active package changed unexpectedly")
        print("PASS: approved addition and modification, archive, main unchanged")
        reject("duplicate-sync", lambda: sync(repo, work, run))
        print("SDD LIFECYCLE SELF-TEST PASSED")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("self-test")
    v = sub.add_parser("validate")
    v.add_argument("--repo", required=True, type=Path)
    v.add_argument("--package", required=True, type=Path)
    for command in ("approve", "review", "accept", "sync"):
        p = sub.add_parser(command)
        p.add_argument("--repo", required=True, type=Path)
        p.add_argument("--run-dir", required=True, type=Path)
        if command == "approve":
            p.add_argument("--package", required=True, type=Path)
            p.add_argument("--expected-sha256", required=True)
        else:
            p.add_argument("--worktree", required=True, type=Path)
        if command == "accept":
            p.add_argument("--expected-sha256", required=True)
    args = parser.parse_args()
    try:
        if args.command == "self-test":
            self_test()
            lifecycle_test()
        else:
            if args.command == "validate":
                result = validate(args.repo, args.package)
            elif args.command == "approve":
                result = approve(args.repo, args.package, args.run_dir, args.expected_sha256)
            elif args.command == "review":
                result = review(args.repo, args.worktree, args.run_dir)
            elif args.command == "accept":
                result = accept(args.repo, args.worktree, args.run_dir, args.expected_sha256)
            else:
                result = sync(args.repo, args.worktree, args.run_dir)
            print(json.dumps(result, indent=2, sort_keys=True))
    except (Invalid, OSError, UnicodeError, json.JSONDecodeError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
