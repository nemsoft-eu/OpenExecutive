"""The API image caps glibc's malloc arenas (``docker/Dockerfile``).

Without the cap, each thread that allocates gets its own arena and freed
memory stays in it, so a long-running instance grows after busy turns and
rarely shrinks. CI never builds the image, so this guards the line itself:
it must be set in the final ``api`` stage, where the server runs.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
DOCKERFILE = REPO_ROOT / "docker" / "Dockerfile"


def _api_stage() -> str:
    text = DOCKERFILE.read_text()
    stages = re.split(r"^FROM\s", text, flags=re.MULTILINE)
    api = [s for s in stages if re.match(r"\S+\s+AS\s+api\s*$", s.splitlines()[0])]
    assert len(api) == 1, "expected exactly one `AS api` stage"
    return api[0]


def test_api_stage_caps_malloc_arenas() -> None:
    values = re.findall(r"^ENV\s+MALLOC_ARENA_MAX=(\d+)\s*$", _api_stage(), flags=re.MULTILINE)
    assert values == ["2"]
