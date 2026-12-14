# -*- coding: utf-8 -*-
"""Tests for the start-up profiler (scripts/startup_profile.py)."""

import importlib
import json
import sys

from app import runtime_preflight

startup_profile = importlib.import_module("scripts.startup_profile")


# ── native libraries ─────────────────────────────────────────────────────────


def test_site_package_of_names_the_package_a_library_ships_in():
    site = "/rt/python/lib/python3.10/site-packages"
    assert (
        startup_profile.site_package_of(f"{site}/sklearn/.dylibs/libomp.dylib")
        == "sklearn"
    )
    assert (
        startup_profile.site_package_of(f"{site}/scipy.libs/libopenblas-r0.3.so")
        == "scipy"
    )
    assert (
        startup_profile.site_package_of(
            f"{site}/numpy/core/_multiarray_umath.cpython-310-darwin.so"
        )
        == "numpy"
    )
    assert (
        startup_profile.site_package_of(f"{site}/_cffi_backend.cpython-310-darwin.so")
        == "_cffi_backend"
    )
    assert (
        startup_profile.site_package_of(
            r"C:\CraftBot\runtime\python\Lib\site-packages\psutil\_psutil_windows.pyd"
        )
        == "psutil"
    )
    assert (
        startup_profile.site_package_of(
            "/usr/lib/python3/dist-packages/yaml/_yaml.cpython-310-x86_64-linux-gnu.so"
        )
        == "yaml"
    )


def test_site_package_of_ignores_libraries_outside_site_packages():
    assert startup_profile.site_package_of("/usr/lib/libSystem.B.dylib") is None
    assert (
        startup_profile.site_package_of(
            "/rt/python/lib/python3.10/lib-dynload/_ssl.cpython-310-darwin.so"
        )
        is None
    )


def test_native_paths_from_proc_maps_lists_each_shared_library_once():
    maps = "\n".join(
        [
            "55d0c0a00000-55d0c0a01000 r--p 00000000 08:01 1 /usr/bin/python3.10",
            "7f0000000000-7f0000001000 r--p 00000000 08:01 2 /usr/lib/x86_64-linux-gnu/libc.so.6",
            "7f0000001000-7f0000002000 r-xp 00001000 08:01 2 /usr/lib/x86_64-linux-gnu/libc.so.6",
            "7f0000003000-7f0000004000 r-xp 00000000 08:01 3 /venv/site-packages/My Pkg/_ext.so",
            "7f0000005000-7f0000006000 r--p 00000000 08:01 4 /tmp/old.so (deleted)",
            "7f0000007000-7f0000008000 r--p 00000000 08:01 5 /usr/lib/locale/locale-archive",
            "7f0000009000-7f000000a000 rw-p 00000000 00:00 0 ",
            "7ffc00000000-7ffc00021000 rw-p 00000000 00:00 0 [stack]",
        ]
    )
    assert startup_profile.native_paths_from_proc_maps(maps) == [
        "/usr/lib/x86_64-linux-gnu/libc.so.6",
        "/venv/site-packages/My Pkg/_ext.so",
        "/tmp/old.so",
    ]


def test_count_by_package_counts_only_site_packages_largest_first():
    site = "/rt/lib/python3.10/site-packages"
    counts = startup_profile.count_by_package(
        [
            "/usr/lib/libSystem.B.dylib",
            f"{site}/scipy/linalg/_flapack.so",
            f"{site}/scipy/.dylibs/libgfortran.5.dylib",
            f"{site}/numpy/core/_multiarray_umath.so",
            f"{site}/aiohttp/_http_parser.so",
        ]
    )
    assert counts == {"scipy": 2, "aiohttp": 1, "numpy": 1}
    assert list(counts) == ["scipy", "aiohttp", "numpy"]


def test_this_process_reports_its_native_libraries():
    assert startup_profile.loaded_native_libraries()


# ── probes ───────────────────────────────────────────────────────────────────


def test_import_skips_the_same_dependency_check_run_py_already_ran():
    assert startup_profile.PREFLIGHT_OK_ENV == runtime_preflight._PREFLIGHT_OK_ENV


def test_child_env_drops_python_overrides(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/elsewhere")
    monkeypatch.setenv(startup_profile.PREFLIGHT_OK_ENV, "1")
    env = startup_profile.child_env({"EXTRA": "x"})
    assert "PYTHONPATH" not in env
    assert startup_profile.PREFLIGHT_OK_ENV not in env
    assert env["PYTHONNOUSERSITE"] == "1"
    assert env["EXTRA"] == "x"


def test_import_probe_runs_in_a_fresh_process_and_reports_back():
    payload = startup_profile.run_probe(
        startup_profile.DEFAULT_TREE, "import", module="json"
    )
    assert payload["seconds"] >= 0
    assert payload["libraries"]


def test_parse_probe_output_reads_the_last_sentinel_line():
    out = "noise\n" + startup_profile.SENTINEL + json.dumps({"seconds": 1.5}) + "\n"
    assert startup_profile.parse_probe_output(out) == {"seconds": 1.5}
    assert startup_profile.parse_probe_output("no result here") is None


# ── report ───────────────────────────────────────────────────────────────────


def _result(label, libs, import_s, check_s, launch_s=None, packages=None):
    metrics = {
        "native_libs": {"value": libs},
        "import_s": {"median": import_s, "runs": [import_s] * 5},
        "check_s": {"median": check_s, "runs": [check_s] * 5},
    }
    if launch_s is not None:
        metrics["launch_s"] = {"median": launch_s, "runs": [launch_s] * 4}
    return {
        "label": label,
        "platform": "darwin-arm64",
        "python": "3.10.16",
        "metrics": metrics,
        "native_libs_by_package": packages or {},
    }


def test_render_table_without_a_baseline():
    table = startup_profile.render_table(_result("after", 36, 1.2, 0.56))
    assert table.splitlines() == [
        "| | Value |",
        "|---|---|",
        "| Native libraries from site-packages, `import app.main` | 36 |",
        "| `import app.main`, dependency check skipped (median of 5) | 1.20 s |",
        "| Launch dependency check (median of 5) | 0.56 s |",
    ]


def test_render_table_with_a_baseline_marks_what_one_side_lacks():
    before = _result("before", 190, 1.9, 1.23, launch_s=6.07)
    after = _result("after", 36, 1.2, 0.56)
    lines = startup_profile.render_table(after, before).splitlines()
    assert lines[0] == "| | Before | After |"
    assert (
        "| Native libraries from site-packages, `import app.main` | 190 | 36 |" in lines
    )
    assert "| Launch until ready (median of 4) | 6.07 s | – |" in lines


def test_render_report_lists_packages_from_both_sides():
    before = _result(
        "base", 190, 1.9, 1.23, packages={"scipy": 80, "sklearn": 60, "numpy": 10}
    )
    after = _result("change", 36, 1.2, 0.56, packages={"numpy": 10, "aiohttp": 4})
    report = startup_profile.render_report(after, before)
    assert report.splitlines()[0] == "base → change (darwin-arm64, Python 3.10.16)"
    assert "| scipy | 80 | 0 |" in report
    assert "| aiohttp | 0 | 4 |" in report


def test_main_writes_json_and_compares_with_a_baseline(tmp_path, monkeypatch, capsys):
    baseline = tmp_path / "before.json"
    baseline.write_text(json.dumps(_result("before", 190, 1.9, 1.23)), encoding="utf-8")
    out = tmp_path / "after.json"
    monkeypatch.setattr(
        startup_profile, "profile", lambda args: _result("after", 36, 1.2, 0.56)
    )
    code = startup_profile.main(["--baseline", str(baseline), "--json", str(out)])
    assert code == 0
    assert json.loads(out.read_text(encoding="utf-8"))["label"] == "after"
    assert (
        "| Launch dependency check (median of 5) | 1.23 s | 0.56 s |"
        in capsys.readouterr().out
    )


def test_profile_rejects_a_folder_that_is_not_craftbot(tmp_path, capsys):
    code = startup_profile.main(["--tree", str(tmp_path)])
    assert code == 1
    assert "not a CraftBot tree" in capsys.readouterr().err


def test_runs_must_be_positive():
    try:
        startup_profile.parse_args(["--runs", "0"])
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("--runs 0 was accepted")


def test_script_runs_as_a_file(tmp_path):
    import subprocess

    done = subprocess.run(
        [sys.executable, str(startup_profile.SCRIPT), "--help"],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0
    assert "--baseline" in done.stdout
