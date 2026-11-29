"""Dated defaults and publishing a finished output without replacing other files."""

import os
import tempfile
from datetime import datetime
from itertools import count
from pathlib import Path


def dated_name(suffix: str) -> str:
    return f"PowerStudio-{datetime.now():%Y%m%d-%H%M%S}{suffix}"


def candidates(path: Path):
    yield path
    for number in count(2):
        yield path.with_name(f"{path.stem}-{number:02d}{path.suffix}")


def temporary_output(path: Path) -> Path:
    handle, name = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".tmp", dir=path.parent)
    os.close(handle)
    return Path(name)


def publish_output(temporary: Path, path: Path) -> Path:
    for target in candidates(path):
        try:
            if os.name == "nt":
                # Windows rename fails if the destination exists.
                temporary.rename(target)
            else:
                os.link(temporary, target)
            return target
        except FileExistsError:
            continue
