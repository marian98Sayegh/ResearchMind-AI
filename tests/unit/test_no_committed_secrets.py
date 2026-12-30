"""Guard: the live database password and any provider key held in .secrets/ must never appear in a tracked file (working tree or any commit)."""
import json
import subprocess
from pathlib import Path
import pytest
from backend.researchmind import settings

ROOT = Path(__file__).resolve().parents[2]


def git(*args):
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git is not available")


def secrets():
    settings.load_env()
    import os
    found = {"RM_DB_PASSWORD": os.environ.get("RM_DB_PASSWORD", "")}
    store = ROOT / ".secrets" / "provider_keys.json"
    if store.exists():
        try:
            for owner, val in json.loads(store.read_text(encoding="utf-8")).items():
                for k, v in (val.items() if isinstance(val, dict) else [(owner, val)]):
                    if isinstance(v, str):
                        found[f"provider key {k}"] = v
        except ValueError:
            pass
    return {name: v for name, v in found.items() if len(v) >= 8}


def test_no_live_secret_is_in_any_tracked_file_or_commit():
    for name, value in secrets().items():
        assert git("grep", "-IlF", "-e", value, "--", ".") == "", f"{name} is in a tracked file"
        assert git("log", "--all", "-S" + value, "--oneline") == "", f"{name} appears in Git history"
