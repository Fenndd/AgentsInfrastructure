"""Shared helpers for tests that run the bundled skill tools as real subprocesses."""
from pathlib import Path
import json
import subprocess
import sys

SOURCE = Path(__file__).resolve().parent.parent
DIGEST = ".agents/skills/command-digest/scripts/digest.py"
CHECKPOINT = ".agents/skills/review-checkpoint/scripts/checkpoint.py"


def tool(base: Path, script: str, root: Path, *args, stdin=None, cwd=None):
    """Run a skill script that lives under `base` against project `root` (working directory defaults to `root`)."""
    done = subprocess.run([sys.executable, "-B", str(base / script), "--root", str(root), *map(str, args)],
                          capture_output=True, text=True, input=stdin, encoding="utf-8", errors="replace", cwd=cwd or root)
    return done


def py(code: str):
    """argv tail that runs a synthetic child command."""
    return [sys.executable, "-c", code]


def install_payload(dest: Path, source: Path = SOURCE) -> list[str]:
    """Copy the README transfer inventory into `dest` the way the transfer procedure describes."""
    import shutil
    from validate_infrastructure import table_rows
    rows = table_rows((source / "README.md").read_text(encoding="utf-8-sig"), "| Source | Destination | Purpose |")
    installed = []
    for src, target, _ in rows:
        if src == "presets/codex-config.toml":
            continue  # optional, merged only after a compatibility check
        if target == "Same path":
            target = src
        elif target.startswith("Merge") and src != ".gitignore":
            continue
        elif src == ".gitignore":
            target = ".gitignore"
        path = source / src
        out = dest / target
        if path.is_dir():
            shutil.copytree(path, out, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, out)
        installed.append(target)
    return installed
