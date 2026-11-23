"""Shorten recorded appmap file names.

Polar parametrizes its endpoint tests with the whole scope list, so the agent's
file name reaches its 255-character cap for most of them. Any tool that derives
a further file name from it (the gold-trace engine prefixes the directory,
giving 262) then fails with ENAMETOOLONG. Renaming is deterministic, so the same
test yields the same name on both revisions.
"""

import hashlib
import sys
from pathlib import Path

LIMIT = 160


def shorten(directory: Path) -> None:
    for path in sorted(directory.rglob("*.appmap.json")):
        name = path.name
        if len(name) <= LIMIT:
            continue
        stem = name[: -len(".appmap.json")]
        digest = hashlib.sha1(stem.encode()).hexdigest()[:8]
        short = f"{stem[: LIMIT - 30]}-{digest}.appmap.json"
        target = path.with_name(short)
        if target != path:
            path.replace(target)


if __name__ == "__main__":
    shorten(Path(sys.argv[1] if len(sys.argv) > 1 else "tmp/appmap"))
