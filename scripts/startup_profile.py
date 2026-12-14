#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Start-up profiler: how long CraftBot takes to start, and what it loads.

Measures a CraftBot tree (this checkout by default), each time in a fresh
process, the way a launch runs it:

    native libraries    native libraries from site-packages that
                        `import app.main` loads. macOS checks each one again
                        the first time it loads after a reboot, so this count
                        drives how slow that launch is.
    import app.main     seconds, without the dependency check: a launch has
                        already run it in run.py by then and skips it here.
    dependency check    seconds for the launch dependency check that run.py
                        runs first (app.runtime_preflight).
    launch until ready  with --launch: seconds from starting run.py to the
                        agent writing its ready marker (STATE_ROOT/.agent-ready).

Each time is the median of --runs fresh processes, after one warm-up run
that is not counted.

Run it with the Python that runs CraftBot, since app.main has to import. For
an install that is <data folder>/runtime/python/python/bin/python3 (Windows:
<data folder>\\runtime\\python\\python\\python.exe).

Usage:
    python scripts/startup_profile.py                         # this checkout
    python scripts/startup_profile.py --tree ../base          # another tree
    python scripts/startup_profile.py --json after.json
    python scripts/startup_profile.py --baseline before.json  # Before | After

Comparing a change: measure the base in a second checkout or worktree, then
the change, and paste the table into the pull request.

    python scripts/startup_profile.py --tree ../base --json before.json
    python scripts/startup_profile.py --baseline before.json

Launch timing (--launch) starts run.py from the tree and stops it after each
run. It refuses to start while something listens on the UI ports, so stop
CraftBot first or give other ports. --state-root keeps the launch away from
real data; a fresh state root takes a longer warm-up run.

    python scripts/startup_profile.py --launch --state-root /tmp/craftbot-profile \\
        --frontend-port 17925 --backend-port 17926 --agent-app-port 13100

Not measured: the first launch after a reboot, which needs a reboot.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

SCRIPT = Path(__file__).resolve()
DEFAULT_TREE = SCRIPT.parent.parent

# Set by run.py once its dependency check passes; app.main then skips its own
# check (app/runtime_preflight.py, _PREFLIGHT_OK_ENV).
PREFLIGHT_OK_ENV = "CRAFTBOT_RUNTIME_PREFLIGHT_OK"
SENTINEL = "__STARTUP_PROFILE__"
NATIVE_SUFFIXES = (".so", ".dylib", ".pyd", ".dll")
SITE_DIRS = ("site-packages", "dist-packages")
PROBE_TIMEOUT_S = 300
RESULTS_VERSION = 1

ROWS = [
    # (metric key, label, timed)
    ("native_libs", "Native libraries from site-packages, `import app.main`", False),
    ("import_s", "`import app.main`, dependency check skipped", True),
    ("check_s", "Launch dependency check", True),
    ("launch_s", "Launch until ready", True),
]


class ProfileError(RuntimeError):
    pass


# ── Native libraries ─────────────────────────────────────────────────────────


def native_paths_from_proc_maps(text: str) -> List[str]:
    """Shared libraries named in a Linux /proc/<pid>/maps listing."""
    paths = []
    seen = set()
    for line in text.splitlines():
        fields = line.split(maxsplit=5)
        if len(fields) < 6:
            continue
        path = fields[5].strip()
        if path.endswith(" (deleted)"):
            path = path[: -len(" (deleted)")]
        name = os.path.basename(path)
        if not path.startswith("/") or not (name.endswith(".so") or ".so." in name):
            continue
        if path not in seen:
            seen.add(path)
            paths.append(path)
    return paths


def loaded_native_libraries() -> List[str]:
    """Paths of the native libraries loaded in this process."""
    if sys.platform == "darwin":
        import ctypes

        libc = ctypes.CDLL(None)
        libc._dyld_get_image_name.restype = ctypes.c_char_p
        count = libc._dyld_image_count()
        names = (libc._dyld_get_image_name(i) for i in range(count))
        return [name.decode("utf-8", "replace") for name in names if name]
    if sys.platform.startswith("linux"):
        with open("/proc/self/maps", encoding="utf-8", errors="replace") as maps:
            return native_paths_from_proc_maps(maps.read())
    import psutil  # a CraftBot dependency

    paths = []
    seen = set()
    for region in psutil.Process().memory_maps():
        path = region.path
        if path.lower().endswith(NATIVE_SUFFIXES) and path not in seen:
            seen.add(path)
            paths.append(path)
    return paths


def site_package_of(path: str) -> Optional[str]:
    """The site-packages entry a library belongs to, or None if it is not
    from site-packages. Wheels keep vendored libraries beside the package
    (scipy/.dylibs, scipy.libs), so both count as the package itself."""
    parts = [part for part in re.split(r"[\\/]", path) if part]
    for i, part in enumerate(parts[:-1]):
        if part.lower() in SITE_DIRS:
            name = parts[i + 1]
            if i + 2 == len(parts):  # a module file directly in site-packages
                name = name.split(".", 1)[0]
            for suffix in (".libs", ".dylibs"):
                if name.endswith(suffix):
                    name = name[: -len(suffix)]
            return name
    return None


def count_by_package(paths: Iterable[str]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for path in paths:
        package = site_package_of(path)
        if package is not None:
            counts[package] = counts.get(package, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


# ── Probes: run in a fresh interpreter rooted at the tree ────────────────────


def _emit(payload: Dict[str, Any]) -> None:
    sys.stdout.write(SENTINEL + json.dumps(payload) + "\n")
    sys.stdout.flush()
    # Skip atexit handlers and thread joins: importing the app can register
    # some (the agent profiler saves its data at exit), and none belong here.
    os._exit(0)


def _enter_tree(tree: str) -> None:
    os.chdir(tree)
    sys.path[0] = tree  # replaces this script's folder


def probe_import(tree: str, module: str) -> None:
    import importlib

    _enter_tree(tree)
    start = time.perf_counter()
    importlib.import_module(module)
    seconds = time.perf_counter() - start
    _emit({"seconds": seconds, "libraries": loaded_native_libraries()})


def probe_check(tree: str) -> None:
    _enter_tree(tree)
    from app.runtime_preflight import check_runtime_dependencies

    start = time.perf_counter()
    result = check_runtime_dependencies(use_conda=False, env_name=None)
    seconds = time.perf_counter() - start
    _emit(
        {
            "seconds": seconds,
            "missing": result.missing,
            "inconclusive": result.inconclusive_reason,
        }
    )


def probe_state_root(tree: str) -> None:
    _enter_tree(tree)
    from app import paths

    _emit({"state_root": str(paths.STATE_ROOT)})


def child_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """The environment CraftBot gives its own interpreter
    (app.python_runtime.isolated_env): nothing from the shell that would make
    it import from elsewhere."""
    env = {
        name: value
        for name, value in os.environ.items()
        if name.upper() not in ("PYTHONPATH", "PYTHONHOME", PREFLIGHT_OK_ENV)
    }
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONUTF8"] = "1"
    env.update(extra or {})
    return env


def parse_probe_output(stdout: str) -> Optional[Dict[str, Any]]:
    for line in reversed(stdout.splitlines()):
        if line.startswith(SENTINEL):
            return json.loads(line[len(SENTINEL) :])
    return None


def run_probe(
    tree: Path, probe: str, *, module: str = "app.main", env_extra=None
) -> Dict[str, Any]:
    cmd = [sys.executable, str(SCRIPT), "--probe", probe, "--tree", str(tree)]
    if probe == "import":
        cmd += ["--module", module]
    try:
        done = subprocess.run(
            cmd,
            cwd=str(tree),
            env=child_env(env_extra),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=PROBE_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        raise ProfileError(f"{probe} probe took over {PROBE_TIMEOUT_S}s")
    payload = parse_probe_output(done.stdout)
    if done.returncode != 0 or payload is None:
        tail = (done.stderr or done.stdout).strip().splitlines()[-5:]
        raise ProfileError(
            f"the {probe} probe failed with {sys.executable} (exit "
            f"{done.returncode}). Run this script with the Python that runs "
            "CraftBot.\n    " + "\n    ".join(tail)
        )
    return payload


# ── Measurements ─────────────────────────────────────────────────────────────


def _progress(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _timed(name: str, runs: int, measure) -> Dict[str, Any]:
    """Median of `runs` calls to measure(), after one uncounted warm-up."""
    measure()
    samples = []
    for i in range(runs):
        seconds = measure()
        samples.append(round(seconds, 3))
        _progress(f"  {name}: run {i + 1}/{runs}  {seconds:.2f} s")
    return {"median": round(statistics.median(samples), 3), "runs": samples}


def measure_import(tree: Path, module: str, runs: int) -> Dict[str, Any]:
    last: Dict[str, Any] = {}

    def once() -> float:
        last.update(
            run_probe(tree, "import", module=module, env_extra={PREFLIGHT_OK_ENV: "1"})
        )
        return last["seconds"]

    timing = _timed(f"import {module}", runs, once)
    by_package = count_by_package(last["libraries"])
    return {
        "import_s": timing,
        "native_libs": {
            "value": sum(by_package.values()),
            "all_native_libs": len(last["libraries"]),
        },
        "native_libs_by_package": by_package,
    }


def measure_check(tree: Path, runs: int) -> Dict[str, Any]:
    last: Dict[str, Any] = {}

    def once() -> float:
        last.update(run_probe(tree, "check"))
        return last["seconds"]

    timing = _timed("dependency check", runs, once)
    if last.get("missing") or last.get("inconclusive"):
        timing["warning"] = (
            f"missing {last.get('missing')}; inconclusive: {last.get('inconclusive')}"
        )
        _progress(f"  warning: dependency check {timing['warning']}")
    return timing


def port_busy(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def _stop_tree(proc: subprocess.Popen) -> None:
    """Stop run.py and everything it started: its process group, and any
    descendant that left it (the way craftbot.py stop and
    app.process_ledger.kill_tree do)."""
    try:
        import psutil

        descendants = psutil.Process(proc.pid).children(recursive=True)
    except Exception:
        descendants = []
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True
        )
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    for child in descendants:
        try:
            child.terminate()
        except Exception:
            pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass
    if os.name != "nt":
        try:
            # macOS answers EPERM for a group left with only zombies.
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    for child in descendants:
        try:
            child.kill()
        except Exception:
            pass
    proc.wait(timeout=30)


def measure_launch(tree: Path, args: argparse.Namespace) -> Dict[str, Any]:
    run_py = tree / "run.py"
    if not run_py.is_file():
        raise ProfileError(f"no run.py in {tree}")
    extra = {"CRAFTBOT_HOME": args.state_root} if args.state_root else None
    state_root = Path(run_probe(tree, "state-root", env_extra=extra)["state_root"])
    ready_file = state_root / ".agent-ready"
    ui_ports = (args.frontend_port, args.backend_port)
    cmd = [str(run_py), "--service", "--no-open-browser"]
    cmd += ["--frontend-port", str(args.frontend_port)]
    cmd += ["--backend-port", str(args.backend_port)]
    cmd += ["--agent-app-port", str(args.agent_app_port)]
    if args.state_root:
        cmd.append(f"--state-root={args.state_root}")
    log_dir = Path(args.launch_logs or tempfile.mkdtemp(prefix="startup-profile-"))
    log_dir.mkdir(parents=True, exist_ok=True)
    _progress(f"  launch: state root {state_root}, logs in {log_dir}")
    launch_count = [0]

    def once() -> float:
        busy = [port for port in ui_ports if port_busy(port)]
        if busy:
            raise ProfileError(
                f"something already listens on port {busy[0]}. Stop CraftBot "
                "(python craftbot.py stop) or pass other --frontend-port, "
                "--backend-port and --agent-app-port values."
            )
        if ready_file.exists():
            ready_file.unlink()
        launch_count[0] += 1
        log_path = log_dir / f"launch-{launch_count[0]:02d}.log"
        popen_kwargs: Dict[str, Any] = {}
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True
        with open(log_path, "w", encoding="utf-8") as log:
            start = time.monotonic()
            proc = subprocess.Popen(
                [sys.executable] + cmd,
                cwd=str(tree),
                env=child_env({"PYTHONUNBUFFERED": "1"}),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                **popen_kwargs,
            )
            ready_s = None
            try:
                while time.monotonic() - start < args.launch_timeout:
                    if ready_file.exists():
                        ready_s = time.monotonic() - start
                        break
                    if proc.poll() is not None:
                        break
                    time.sleep(0.05)
                if ready_s is not None:
                    time.sleep(args.settle)  # let background start-up finish
            finally:
                _stop_tree(proc)
                if ready_file.exists():
                    ready_file.unlink()
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline and any(map(port_busy, ui_ports)):
                    time.sleep(0.25)
        if ready_s is None:
            raise ProfileError(
                f"CraftBot was not ready within {args.launch_timeout}s "
                f"(exit {proc.returncode}); see {log_path}"
            )
        return ready_s

    result = _timed("launch until ready", args.launch_runs, once)
    result["state_root"] = str(state_root)
    return result


# ── Results ──────────────────────────────────────────────────────────────────


def _git(tree: Path, *args: str) -> Optional[str]:
    try:
        done = subprocess.run(
            ["git", "-C", str(tree), *args], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def describe_tree(tree: Path) -> Dict[str, Optional[str]]:
    commit = _git(tree, "rev-parse", "--short", "HEAD")
    branch = _git(tree, "rev-parse", "--abbrev-ref", "HEAD")
    dirty = bool(_git(tree, "status", "--porcelain", "--untracked-files=no"))
    version_file = tree / "VERSION"
    version = (
        version_file.read_text(encoding="utf-8").strip()
        if version_file.is_file()
        else None
    )
    if commit:
        label = f"{branch}@{commit}" if branch and branch != "HEAD" else commit
        label += "+dirty" if dirty else ""
    elif version:
        label = f"v{version}"
    else:
        label = tree.name
    return {"label": label, "commit": commit, "branch": branch, "version": version}


def _format(key: str, metric: Optional[Dict[str, Any]]) -> str:
    if not metric:
        return "–"
    if key == "native_libs":
        return str(metric["value"])
    return f"{metric['median']:.2f} s"


def _row_label(label: str, timed: bool, results: Iterable[Dict], key: str) -> str:
    if not timed:
        return label
    counts = {len(r["metrics"][key]["runs"]) for r in results if key in r["metrics"]}
    if len(counts) == 1:
        return f"{label} (median of {counts.pop()})"
    return f"{label} (median)"


def render_table(after: Dict[str, Any], before: Optional[Dict[str, Any]] = None) -> str:
    results = [r for r in (before, after) if r]
    lines = []
    if before:
        lines += ["| | Before | After |", "|---|---|---|"]
    else:
        lines += ["| | Value |", "|---|---|"]
    for key, label, timed in ROWS:
        if not any(key in r["metrics"] for r in results):
            continue
        cells = [_format(key, r["metrics"].get(key)) for r in results]
        lines.append(
            f"| {_row_label(label, timed, results, key)} | " + " | ".join(cells) + " |"
        )
    return "\n".join(lines)


def render_packages(
    after: Dict[str, Any], before: Optional[Dict[str, Any]] = None, top: int = 10
) -> str:
    now = after.get("native_libs_by_package") or {}
    then = (before or {}).get("native_libs_by_package") or {}
    names = sorted(
        set(now) | set(then),
        key=lambda name: (-max(now.get(name, 0), then.get(name, 0)), name),
    )[:top]
    if not names:
        return ""
    if before:
        lines = ["| Package | Before | After |", "|---|---|---|"]
        lines += [f"| {n} | {then.get(n, 0)} | {now.get(n, 0)} |" for n in names]
    else:
        lines = ["| Package | Native libraries |", "|---|---|"]
        lines += [f"| {n} | {now.get(n, 0)} |" for n in names]
    return "\n".join(lines)


def render_report(
    after: Dict[str, Any], before: Optional[Dict[str, Any]] = None
) -> str:
    where = f"{after['platform']}, Python {after['python']}"
    if before:
        heading = f"{before['label']} → {after['label']} ({where})"
    else:
        heading = f"{after['label']} ({where})"
    parts = [heading, "", render_table(after, before)]
    packages = render_packages(after, before)
    if packages:
        parts += ["", "Packages with the most native libraries:", "", packages]
    return "\n".join(parts)


def profile(args: argparse.Namespace) -> Dict[str, Any]:
    tree = Path(args.tree).resolve()
    if not (tree / "app" / "main.py").is_file():
        raise ProfileError(f"{tree} is not a CraftBot tree (no app/main.py)")
    described = describe_tree(tree)
    result: Dict[str, Any] = {
        "version": RESULTS_VERSION,
        "label": args.label or described["label"],
        "tree": str(tree),
        "commit": described["commit"],
        "craftbot_version": described["version"],
        "python": platform.python_version(),
        "interpreter": sys.executable,
        "platform": f"{sys.platform}-{platform.machine()}",
        "measured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "metrics": {},
    }
    _progress(f"Profiling {result['label']} with {sys.executable}")
    imported = measure_import(tree, args.module, args.runs)
    result["metrics"]["native_libs"] = imported["native_libs"]
    result["metrics"]["import_s"] = imported["import_s"]
    result["native_libs_by_package"] = imported["native_libs_by_package"]
    result["metrics"]["check_s"] = measure_check(tree, args.runs)
    if args.launch:
        result["metrics"]["launch_s"] = measure_launch(tree, args)
    return result


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Measure how long CraftBot takes to start and what it loads.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("Usage:", 1)[1].split("Not measured", 1)[0].rstrip(),
    )
    parser.add_argument(
        "--tree",
        default=str(DEFAULT_TREE),
        help="CraftBot tree to measure (default: this checkout)",
    )
    parser.add_argument(
        "--runs", type=int, default=5, help="timed runs per measurement (default: 5)"
    )
    parser.add_argument(
        "--label", help="name for these results (default: branch@commit)"
    )
    parser.add_argument("--json", metavar="PATH", help="also write the results as JSON")
    parser.add_argument(
        "--baseline",
        metavar="PATH",
        help="JSON from an earlier run: print Before | After",
    )
    parser.add_argument("--module", default="app.main", help=argparse.SUPPRESS)

    launch = parser.add_argument_group("launch timing")
    launch.add_argument(
        "--launch",
        action="store_true",
        help="also time run.py until the agent is ready",
    )
    launch.add_argument(
        "--launch-runs", type=int, default=4, help="timed launches (default: 4)"
    )
    launch.add_argument(
        "--state-root", help="data folder for the launches (default: the tree's own)"
    )
    launch.add_argument("--frontend-port", type=int, default=7925)
    launch.add_argument("--backend-port", type=int, default=7926)
    launch.add_argument("--agent-app-port", type=int, default=3100)
    launch.add_argument(
        "--launch-timeout",
        type=float,
        default=180,
        help="seconds to wait for ready (default: 180)",
    )
    launch.add_argument(
        "--settle",
        type=float,
        default=10,
        help="seconds to let start-up finish before stopping (default: 10)",
    )
    launch.add_argument(
        "--launch-logs",
        metavar="DIR",
        help="where to keep each launch's output (default: a temp folder)",
    )

    parser.add_argument(
        "--probe", choices=["import", "check", "state-root"], help=argparse.SUPPRESS
    )
    args = parser.parse_args(argv)
    if args.runs < 1 or args.launch_runs < 1:
        parser.error("--runs and --launch-runs must be at least 1")
    return args


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    if args.probe == "import":
        probe_import(args.tree, args.module)
    elif args.probe == "check":
        probe_check(args.tree)
    elif args.probe == "state-root":
        probe_state_root(args.tree)

    before = None
    if args.baseline:
        before = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    try:
        result = profile(args)
    except ProfileError as exc:
        print(f"startup_profile: {exc}", file=sys.stderr)
        return 1
    if args.json:
        Path(args.json).write_text(
            json.dumps(result, indent=1) + "\n", encoding="utf-8"
        )
    print()
    print(render_report(result, before))
    return 0


if __name__ == "__main__":
    sys.exit(main())
