#!/usr/bin/python3

import fcntl
import signal
import time
import urllib.request
import re
import json
import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

VERSION = "0.5"
ROOT = Path.home() / "projects/agentworkflow"
MAIN = ROOT / "main"
WORKTREES = ROOT / "worktrees"
STATE = Path.home() / ".agentworkflow/state/agentworkflow"
REGISTRY = STATE / "registry.json"
LOCK = STATE / "registry.lock"

BASELINE = "ec252b43d61294981fba624c55a1e6f8db7410e0"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def git(wt, *args):
    return subprocess.check_output(
        ["git", "-C", str(wt), *args],
        text=True,
    )


def discover():
    records = {}

    raw = git(MAIN, "worktree", "list", "--porcelain", "-z")

    for block in raw.split("\0\0"):
        record = {}

        for field in block.split("\0"):
            if not field:
                continue

            key, _, value = field.partition(" ")
            record[key] = value

        if "worktree" in record:
            records[record["worktree"]] = record

    return records


def port_occupied(port):
    result = subprocess.check_output(
        ["ss", "-H", "-ltn", f"sport = :{port}"],
        text=True,
    )

    return bool(result.strip())


@contextmanager
def registry_lock():
    STATE.mkdir(parents=True, mode=0o700, exist_ok=True)

    require(
        STATE.is_dir() and not STATE.is_symlink(),
        "Invalid state directory",
    )

    fd = os.open(
        LOCK,
        os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
        0o600,
    )

    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def save_registry(data):
    fd, filename = tempfile.mkstemp(
        prefix="registry-",
        suffix=".tmp",
        dir=STATE,
    )

    try:
        with os.fdopen(fd, "w") as file:
            json.dump(data, file, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())

        os.replace(filename, REGISTRY)

        directory = os.open(STATE, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    finally:
        Path(filename).unlink(missing_ok=True)


def load_registry():
    require(
        REGISTRY.is_file() and not REGISTRY.is_symlink(),
        "Registry missing or invalid; reconciliation required",
    )

    data = json.loads(REGISTRY.read_text())

    require(data["schemaVersion"] == 1, "Unsupported schema")
    require(data["projectRoot"] == str(ROOT), "Project mismatch")
    require(isinstance(data["worktrees"], dict), "Invalid registry")

    slots = set()

    for name, entry in data["worktrees"].items():
        require(
            name == Path(name).name and name not in ("", ".", ".."),
            "Invalid worktree name",
        )

        require(
            entry["path"] == str(WORKTREES / name),
            f"Invalid worktree path: {name}",
        )

        slot = entry["slot"]

        require(
            type(slot) is int and 0 <= slot <= 99,
            f"Invalid slot: {name}",
        )

        require(slot not in slots, f"Duplicate slot: {slot}")
        slots.add(slot)

        require(
            entry["devPort"] == 5173 + slot,
            f"Invalid dev port: {name}",
        )

        require(
            entry["e2ePort"] == 6101 + slot,
            f"Invalid E2E port: {name}",
        )

    return data


def initialize():
    require(
        not REGISTRY.exists() and not REGISTRY.is_symlink(),
        "Registry already exists",
    )

    actual = discover()
    entries = {}

    for slot, name in enumerate(["feature-a", "feature-b"]):
        wt = WORKTREES / name
        branch = f"eval/{name}"

        record = actual.get(str(wt), {})

        require(record.get("HEAD") == BASELINE, f"HEAD mismatch: {name}")

        require(
            record.get("branch") == f"refs/heads/{branch}",
            f"Branch mismatch: {name}",
        )

        require(
            not git(wt, "status", "--porcelain").strip(),
            f"Dirty worktree: {name}",
        )

        dev_port = 5173 + slot
        e2e_port = 6101 + slot

        for port in [dev_port, e2e_port]:
            require(not port_occupied(port), f"Port occupied: {port}")

        entries[name] = {
            "path": str(wt),
            "branch": branch,
            "baseCommit": BASELINE,
            "slot": slot,
            "devPort": dev_port,
            "e2ePort": e2e_port,
            "process": None,
        }

    save_registry({
        "schemaVersion": 1,
        "projectRoot": str(ROOT),
        "worktrees": entries,
    })

    print("Registry initialized: 2 managed worktrees")


def list_worktrees():
    data = load_registry()
    actual = discover()

    managed = []
    unmanaged = []

    for name, entry in sorted(data["worktrees"].items()):
        path = entry["path"]
        record = actual.get(path)

        matches = (
            record is not None
            and record.get("branch") == "refs/heads/" + entry["branch"]
            and Path(path).is_dir()
        )

        managed.append({
            "name": name,
            "branch": entry["branch"],
            "slot": entry["slot"],
            "head": record.get("HEAD") if record else None,
            "status": "present" if matches else "drift",
            "dirty": bool(
                git(path, "status", "--porcelain").strip()
            ) if matches else None,
            "devPort": entry["devPort"],
            "devListening": port_occupied(entry["devPort"]),
            "e2ePort": entry["e2ePort"],
            "e2eListening": port_occupied(entry["e2ePort"]),
        })

    registered = {
        entry["path"] for entry in data["worktrees"].values()
    }

    for path, record in sorted(actual.items()):
        if path not in registered:
            unmanaged.append({
                "path": path,
                "branch": record.get("branch"),
                "head": record.get("HEAD"),
            })

    print(json.dumps({
        "managerVersion": VERSION,
        "managed": managed,
        "unmanaged": unmanaged,
    }, indent=2))



def require_managed(data, name):
    require(
        name in data["worktrees"],
        f"Unknown managed worktree: {name}",
    )

    entry = data["worktrees"][name]
    wt = Path(entry["path"])
    record = discover().get(str(wt), {})

    require(
        wt.is_dir() and not wt.is_symlink(),
        f"Invalid worktree directory: {name}",
    )

    require(
        record.get("branch") == "refs/heads/" + entry["branch"],
        f"Worktree drift: {name}",
    )

    require(
        git(wt, "rev-parse", "--show-toplevel").strip() == str(wt),
        f"Incorrect worktree root: {name}",
    )

    return entry, wt


def allocate_slot(data):
    used = {
        entry["slot"]
        for entry in data["worktrees"].values()
    }

    for slot in range(100):
        if slot in used:
            continue

        dev = 5173 + slot
        e2e = 6101 + slot

        if port_occupied(dev) or port_occupied(e2e):
            continue

        return slot

    raise RuntimeError("No available worktree slots")


def create_worktree(name, branch):
    require(
        re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", name),
        "Invalid worktree name",
    )

    require(
        re.fullmatch(r"(feat|fix|chore|eval)/[a-z0-9][a-z0-9-]*", branch),
        "Invalid branch name",
    )

    subprocess.run(
        ["git", "check-ref-format", "refs/heads/" + branch],
        check=True,
    )

    data = load_registry()

    require(
        name not in data["worktrees"],
        f"Worktree already managed: {name}",
    )

    for existing in data["worktrees"]:
        require_managed(data, existing)

    wt = WORKTREES / name

    require(
        not wt.exists() and not wt.is_symlink(),
        f"Worktree directory already exists: {wt}",
    )

    result = subprocess.run(
        [
            "git", "-C", str(MAIN),
            "show-ref", "--verify", "--quiet",
            "refs/heads/" + branch,
        ]
    )

    require(result.returncode == 1, f"Branch exists or check failed: {branch}")

    require(
        str(wt) not in discover(),
        f"Worktree already registered in Git: {wt}",
    )

    require(
        git(MAIN, "branch", "--show-current").strip() == "main",
        "Integration checkout is not on main",
    )

    require(
        not git(MAIN, "status", "--porcelain",
                "--untracked-files=all").strip(),
        "Integration checkout is dirty",
    )

    base_commit = git(
        MAIN, "rev-parse", "--verify",
        "refs/heads/main^{commit}",
    ).strip()

    slot = allocate_slot(data)

    entry = {
        "path": str(wt),
        "branch": branch,
        "baseCommit": base_commit,
        "slot": slot,
        "devPort": 5173 + slot,
        "e2ePort": 6101 + slot,
        "process": None,
    }

    # Persist allocation before Git mutation.
    # Preserve it for reconciliation if creation fails.
    data["worktrees"][name] = entry
    save_registry(data)

    subprocess.run(
        [
            "git", "-C", str(MAIN),
            "worktree", "add",
            "-b", branch,
            str(wt), base_commit,
        ],
        check=True,
    )

    require_managed(data, name)

    require(
        git(wt, "rev-parse", "HEAD").strip() == base_commit,
        "Unexpected baseline commit",
    )

    print(json.dumps(entry, indent=2))


def provision_worktree(name):
    data = load_registry()
    entry, wt = require_managed(data, name)

    require(
        entry["process"] is None,
        "Managed process exists",
    )

    require(
        not git(wt, "status", "--porcelain").strip(),
        "Worktree is dirty; review required",
    )

    require(
        git(wt, "rev-parse", "HEAD").strip() == entry["baseCommit"],
        "Provisioning requires the original baseline",
    )

    modules = wt / "node_modules"

    require(
        not modules.exists() and not modules.is_symlink(),
        "node_modules already exists; review required",
    )

    for port in [entry["devPort"], entry["e2ePort"]]:
        require(not port_occupied(port), f"Port occupied: {port}")

    protected = [
        wt / "package.json",
        wt / "pnpm-lock.yaml",
        wt / "pnpm-workspace.yaml",
    ]

    before = {
        path: path.read_bytes()
        for path in protected
    }

    env = os.environ.copy()
    env["CI"] = "true"
    env["PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD"] = "1"

    subprocess.run(
        [
            "./scripts/aw", "install",
            "--offline",
            "--frozen-lockfile",
            "--ignore-pnpmfile",
            "--reporter=append-only",
        ],
        cwd=wt,
        env=env,
        stdin=subprocess.DEVNULL,
        check=True,
    )

    require(
        modules.is_dir() and not modules.is_symlink(),
        "Dependency installation incomplete",
    )

    require(
        all(path.read_bytes() == value for path, value in before.items()),
        "Dependency configuration changed",
    )

    require(
        not git(wt, "status", "--porcelain").strip(),
        "Provisioning modified tracked files",
    )

    print(f"Provisioned: {name}")



def boot_id():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def process_info(pid):
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return None

    fields = raw.rsplit(")", 1)[1].split()

    return {
        "pid": pid,
        "state": fields[0],
        "sid": int(fields[3]),
        "startTicks": int(fields[19]),
    }


def process_matches(record):
    if record["bootId"] != boot_id():
        return False

    info = process_info(record["pid"])

    return (
        info is not None
        and info["state"] != "Z"
        and info["sid"] == record["pid"]
        and info["startTicks"] == record["startTicks"]
    )


def session_members(sid):
    result = subprocess.run(
        ["ps", "-s", str(sid), "-o", "pid=,stat="],
        capture_output=True,
        text=True,
    )

    require(
        result.returncode in (0, 1),
        "Cannot inspect process session",
    )

    return [
        int(pid)
        for pid, status in (
            line.split()
            for line in result.stdout.splitlines()
        )
        if not status.startswith("Z")
    ]


def socket_info(port):
    return subprocess.check_output(
        ["ss", "-H", "-ltnp", f"sport = :{port}"],
        text=True,
    ).strip()


def verify_listener(wt, port, record):
    raw = socket_info(port)

    require(bool(raw), f"Missing listener: {port}")

    for line in raw.splitlines():
        require(
            line.split()[3] == f"127.0.0.1:{port}",
            "Unexpected listener address",
        )

    pids = re.findall(r"pid=(\d+)", raw)

    require(bool(pids), "Cannot identify listener process")

    for pid in map(int, pids):
        info = process_info(pid)

        require(
            info is not None and info["sid"] == record["pid"],
            "Unexpected listener session",
        )

        require(
            Path(f"/proc/{pid}/cwd").resolve(strict=True) == wt,
            "Unexpected listener worktree",
        )


def check_http(port):
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({})
    )

    with opener.open(
        f"http://127.0.0.1:{port}/",
        timeout=1,
    ) as response:
        require(response.status == 200, "Unexpected HTTP status")


def status_worktree(name):
    data = load_registry()
    entry, wt = require_managed(data, name)

    record = entry["process"]
    listening = port_occupied(entry["devPort"])

    if record is None:
        state = "occupied" if listening else "stopped"

    elif not process_matches(record):
        state = "stale"

    elif not listening:
        state = "unhealthy"

    else:
        verify_listener(wt, entry["devPort"], record)
        state = "running"

    print(json.dumps({
        "name": name,
        "state": state,
        "branch": entry["branch"],
        "devPort": entry["devPort"],
        "e2ePort": entry["e2ePort"],
        "url": f"http://127.0.0.1:{entry['devPort']}/",
        "process": record,
        "dirty": bool(git(wt, "status", "--porcelain").strip()),
    }, indent=2))


def start_server(name):
    data = load_registry()
    entry, wt = require_managed(data, name)

    require(
        entry["process"] is None,
        "Managed process already recorded",
    )

    require(
        (wt / "node_modules").is_dir()
        and not (wt / "node_modules").is_symlink(),
        "Dependencies are not provisioned",
    )

    require(
        hasattr(os, "pidfd_open")
        and hasattr(signal, "pidfd_send_signal"),
        "PID file descriptor support is required",
    )

    port = entry["devPort"]

    for candidate in [port, entry["e2ePort"]]:
        require(
            not port_occupied(candidate),
            f"Port occupied: {candidate}",
        )

    logs = STATE / "logs"
    logs.mkdir(mode=0o700, exist_ok=True)

    require(
        logs.is_dir() and not logs.is_symlink(),
        "Invalid log directory",
    )

    fd, filename = tempfile.mkstemp(
        prefix=f"{name}-",
        suffix=".log",
        dir=logs,
    )

    with os.fdopen(fd, "w") as log:
        process = subprocess.Popen(
            [
                "./scripts/aw", "dev",
                "--host", "127.0.0.1",
                "--port", str(port),
                "--strictPort",
            ],
            cwd=wt,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    info = process_info(process.pid)

    require(
        info is not None and info["sid"] == process.pid,
        f"Cannot establish process identity; log: {filename}",
    )

    record = {
        "pid": process.pid,
        "startTicks": info["startTicks"],
        "bootId": boot_id(),
        "log": filename,
    }

    entry["process"] = record

    try:
        save_registry(data)
    except Exception:
        process.terminate()
        raise

    deadline = time.monotonic() + 15

    while time.monotonic() < deadline:
        require(
            process.poll() is None,
            f"Server exited; log: {filename}",
        )

        if port_occupied(port):
            verify_listener(wt, port, record)

            try:
                check_http(port)
            except OSError:
                time.sleep(0.1)
                continue

            print(f"Started: {name}")
            print(f"URL: http://127.0.0.1:{port}/")
            print(f"Session: {process.pid}")
            print(f"Log: {filename}")
            return

        time.sleep(0.1)

    raise RuntimeError(
        f"Server readiness timeout; inspect state and log: {filename}"
    )


def wait_session(sid, seconds):
    deadline = time.monotonic() + seconds

    while time.monotonic() < deadline:
        if not session_members(sid):
            return True

        time.sleep(0.05)

    return not session_members(sid)


def stop_server(name):
    data = load_registry()
    entry, wt = require_managed(data, name)

    record = entry["process"]
    port = entry["devPort"]

    if record is None:
        require(
            not port_occupied(port),
            "Unmanaged listener; refusing to signal",
        )

        print(f"Already stopped: {name}")
        return

    require(
        process_matches(record),
        "Stale process identity; reconciliation required",
    )

    sid = record["pid"]

    if port_occupied(port):
        verify_listener(wt, port, record)

    handles = {}

    try:
        # Capture verified process identities before signalling.
        for pid in session_members(sid):
            before = process_info(pid)

            if before is None or before["sid"] != sid:
                continue

            try:
                fd = os.pidfd_open(pid)
            except ProcessLookupError:
                continue

            after = process_info(pid)

            if (
                after is None
                or after["sid"] != sid
                or after["startTicks"] != before["startTicks"]
            ):
                os.close(fd)
                continue

            handles[pid] = fd

        require(
            sid in handles and process_matches(record),
            "Session leader identity changed",
        )

        def send(fd, sig):
            try:
                signal.pidfd_send_signal(fd, sig)
            except ProcessLookupError:
                pass

        send(handles[sid], signal.SIGTERM)

        if not wait_session(sid, 2):
            for fd in handles.values():
                send(fd, signal.SIGTERM)

        if not wait_session(sid, 2):
            for fd in handles.values():
                send(fd, signal.SIGKILL)

        require(
            wait_session(sid, 3),
            "Remaining session processes; reconciliation required",
        )

        require(
            not port_occupied(port),
            "Port still occupied; reconciliation required",
        )

        entry["process"] = None
        save_registry(data)

        print(f"Stopped: {name}")
        print(f"PASS: Port {port} released")

    finally:
        for fd in handles.values():
            os.close(fd)



@contextmanager
def task_lock(name):
    require(
        re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", name),
        "Invalid worktree name",
    )

    directory = STATE / "leases"
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)

    require(
        directory.is_dir() and not directory.is_symlink(),
        "Invalid lease directory",
    )

    fd = os.open(
        directory / f"{name}.lock",
        os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
        0o600,
    )

    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(f"Worktree busy: {name}")

        yield

    finally:
        os.close(fd)


def require_idle(entry):
    require(
        entry["process"] is None,
        "Managed process exists; stop or recover first",
    )

    for port in [entry["devPort"], entry["e2ePort"]]:
        require(not port_occupied(port), f"Port occupied: {port}")


def execute_task(name, command):
    with registry_lock():
        data = load_registry()
        entry, wt = require_managed(data, name)
        require_idle(entry)

        require(
            (wt / "node_modules").is_dir()
            and not (wt / "node_modules").is_symlink(),
            "Dependencies are not provisioned",
        )

    launcher = Path.home() / ".agentworkflow/bin/aw-codex"

    env = os.environ.copy()

    if command == "agent":
        args = [str(launcher), "run", str(wt)]

    elif command == "check":
        args = [
            str(launcher), "probe", str(wt),
            "pnpm", "--silent", "run", "check:json",
        ]

    elif command == "accept":
        env["AW_E2E_PORT"] = str(entry["e2ePort"])
        args = ["./scripts/aw", "run", "check:host"]

    else:
        raise RuntimeError("Unknown execution command")

    result = subprocess.run(args, cwd=wt, env=env)

    if result.returncode:
        code = result.returncode
        raise SystemExit(code if code > 0 else 128 - code)


def recover_worktree(name):
    data = load_registry()
    entry, wt = require_managed(data, name)

    record = entry["process"]

    require(record is not None, "No process record to recover")
    require(not process_matches(record), "Process is still active")

    if record["bootId"] == boot_id():
        require(
            not session_members(record["pid"]),
            "Session still has live processes",
        )

    for port in [entry["devPort"], entry["e2ePort"]]:
        require(not port_occupied(port), f"Port occupied: {port}")

    entry["process"] = None
    save_registry(data)

    print(f"Recovered stale process record: {name}")


def remove_worktree(name, discard_generated):
    data = load_registry()
    entry, wt = require_managed(data, name)

    require_idle(entry)

    require(
        not git(wt, "status", "--porcelain",
                "--untracked-files=all").strip(),
        "Dirty worktree; removal refused",
    )

    head = git(wt, "rev-parse", "HEAD").strip()

    if head != entry["baseCommit"]:
        integrated = subprocess.run([
            "git", "-C", str(MAIN),
            "merge-base", "--is-ancestor", head, "main",
        ])

        require(
            integrated.returncode == 0,
            "Unintegrated commits; removal refused",
        )

    known = {
        "node_modules/",
        "dist/",
        "coverage/",
        ".aw-tmp/",
        "test-results/",
        "playwright-report/",
    }

    ignored = set(filter(None, git(
        wt,
        "ls-files",
        "--others",
        "--ignored",
        "--exclude-standard",
        "--directory",
        "-z",
    ).split("\0")))

    unknown = ignored - known

    require(
        not unknown,
        f"Unknown ignored artifacts: {sorted(unknown)}",
    )

    require(
        not ignored or discard_generated,
        f"Generated artifacts require approval: {sorted(ignored)}",
    )

    subprocess.run(
        ["git", "-C", str(MAIN), "worktree", "remove", str(wt)],
        check=True,
    )

    require(not wt.exists(), "Worktree directory remains")
    require(str(wt) not in discover(), "Git registration remains")

    del data["worktrees"][name]
    save_registry(data)

    print(f"Removed: {name}")
    print(f"Branch preserved: {entry['branch']}")
    print(f"Released slot: {entry['slot']}")


def main():
    args = sys.argv[1:]

    if args == ["--version"]:
        print(VERSION)
        return

    require(bool(args), "Command required")

    command = args[0]

    if args in (["init"], ["list"]):
        with registry_lock():
            initialize() if command == "init" else list_worktrees()
        return

    require(len(args) >= 2, "Worktree name required")

    name = args[1]

    if command == "status" and len(args) == 2:
        with registry_lock():
            status_worktree(name)
        return

    with task_lock(name):
        if command in ("agent", "check"):
            require(len(args) == 2, "Invalid arguments")
            execute_task(name, command)
            return

        if command == "accept":
            require(
                args[2:] == ["--reviewed"],
                "Human review required: --reviewed",
            )
            execute_task(name, command)
            return

        with registry_lock():
            if command == "create":
                require(
                    len(args) == 4 and args[2] == "--branch",
                    "Expected --branch",
                )
                create_worktree(name, args[3])

            elif command == "provision" and len(args) == 2:
                provision_worktree(name)

            elif command == "start":
                require(
                    args[2:] == ["--reviewed"],
                    "Human review required: --reviewed",
                )
                start_server(name)

            elif command == "stop" and len(args) == 2:
                stop_server(name)

            elif command == "recover":
                require(
                    args[2:] == ["--reviewed"],
                    "Human review required: --reviewed",
                )
                recover_worktree(name)

            elif command == "remove":
                require(
                    args[2:] in ([], ["--discard-generated"]),
                    "Invalid removal arguments",
                )
                remove_worktree(
                    name,
                    args[2:] == ["--discard-generated"],
                )

            else:
                raise RuntimeError("Invalid command or arguments")

if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"AgentWorkflow: {error}", file=sys.stderr)
        sys.exit(2)
