"""Resolve one tagged core's release platforms, in profile-check priority order."""

import json
from pathlib import Path
import sys
import tomllib

from build_binaries import ANDROID, ARMV7, LINUX, LINUX_ARM64, PLATFORMS


CONFIG = "retroflux.toml"
MAX_CONFIG_BYTES = 1024 * 1024
RUNNERS = {
    LINUX: "ubuntu-24.04",
    LINUX_ARM64: "ubuntu-24.04-arm",
    "aarch64-apple-darwin": "macos-15",
    "x86_64-pc-windows-msvc": "windows-2025",
}


def parse(data):
    release = tomllib.loads(data.decode("utf-8")).get("release", {})
    if not isinstance(release, dict) or release.keys() - {"exclude_targets"}:
        raise ValueError("expected [release] with optional exclude_targets in retroflux.toml")
    excluded = release.get("exclude_targets", [])
    if not isinstance(excluded, list) or not all(isinstance(name, str) for name in excluded):
        raise ValueError("release.exclude_targets must be a list of platform names")
    if len(set(excluded)) != len(excluded):
        raise ValueError("duplicate platform in release.exclude_targets")
    unknown = set(excluded) - set(PLATFORMS.values())
    if unknown:
        raise ValueError(f"unknown release targets: {sorted(unknown)}")
    selected = {triple: name for triple, name in PLATFORMS.items() if name not in excluded}
    if not selected:
        raise ValueError("at least one release target must remain enabled")
    return selected


def selected(root):
    path = root / CONFIG
    if not path.exists():
        return parse(b"")
    if path.stat().st_size > MAX_CONFIG_BYTES:
        raise ValueError(f"oversized {CONFIG}")
    return parse(path.read_bytes())


def matrix(targets):
    jobs = []
    for host, runner in RUNNERS.items():
        android = host == LINUX and ANDROID in targets
        miyoo = host == LINUX and ARMV7 in targets
        if host in targets or android or miyoo:
            jobs.append(dict(runner=runner, android=android, miyoo=miyoo))
    return {"include": jobs}


if __name__ == "__main__":
    print(json.dumps(matrix(selected(Path(sys.argv[1])))))
