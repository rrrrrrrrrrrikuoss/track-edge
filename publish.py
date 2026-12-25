"""Export current TRACK EDGE state and UI to docs/ for Cloudflare Pages static hosting."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from typing import Any

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOCS_DIR = os.path.join(BASE_DIR, "docs")
INDEX_SRC = os.path.join(BASE_DIR, "index.html")
INDEX_DST = os.path.join(DOCS_DIR, "index.html")
STATE_DST = os.path.join(DOCS_DIR, "state.json")
FALLBACK_GIT = r"C:\Users\rrrrr\.local\mingit\cmd\git.exe"

if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)


def _git_bin() -> str:
    return shutil.which("git") or FALLBACK_GIT


def export_docs() -> tuple[int, int]:
    import server

    os.makedirs(DOCS_DIR, exist_ok=True)
    state = server.build_state_response()
    with open(STATE_DST, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, separators=(",", ":"))
    shutil.copyfile(INDEX_SRC, INDEX_DST)
    return os.path.getsize(INDEX_DST), os.path.getsize(STATE_DST)


def git_push_docs() -> bool:
    git = _git_bin()
    subprocess.run([git, "add", "docs/"], cwd=BASE_DIR, check=True)
    diff = subprocess.run([git, "diff", "--cached", "--quiet"], cwd=BASE_DIR)
    if diff.returncode == 0:
        return False
    subprocess.run([git, "commit", "-m", "Update TRACK EDGE data"], cwd=BASE_DIR, check=True)
    subprocess.run([git, "push"], cwd=BASE_DIR, check=True)
    return True


def publish(push: bool = True) -> dict[str, Any]:
    idx_size, st_size = export_docs()
    pushed = False
    status_note = "exported"
    if push:
        pushed = git_push_docs()
        status_note = "pushed" if pushed else "no changes (skipped push)"
    msg = f"docs/index.html ({idx_size:,}B), docs/state.json ({st_size:,}B) - {status_note}"
    return {
        "ok": True,
        "pushed": pushed,
        "indexBytes": idx_size,
        "stateBytes": st_size,
        "message": msg,
    }


def main() -> None:
    do_push = "--push" in sys.argv[1:]
    res = publish(push=do_push)
    print(res["message"])


if __name__ == "__main__":
    main()
