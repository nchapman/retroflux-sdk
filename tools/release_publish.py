"""Check an entire release, then publish source before binaries without replacing assets."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import zipfile

import release_notices
import release_targets
from release_source import PRODUCTS
from package_core import NUMBER, TARGETS, digest, regular, sums


def archived_targets(path, stem, revision):
    # A missing ZIP must never be interpreted as an opt-out. Only the
    # corresponding source archive can narrow the expected set.
    regular(path)
    commit = f"{stem}/REVISION"
    config = f"{stem}/{release_targets.CONFIG}"
    limits = {commit: 42, config: release_targets.MAX_CONFIG_BYTES}
    metadata = {}
    with tarfile.open(path, "r|gz") as archive:
        for member in archive:
            if member.name not in limits:
                continue
            if not member.isfile() or member.name in metadata:
                raise ValueError(f"expected one regular file for {member.name}")
            if member.size > limits[member.name]:
                raise ValueError(f"oversized source metadata: {member.name}")
            metadata[member.name] = archive.extractfile(member).read()
    if commit not in metadata:
        raise ValueError("source archive missing REVISION")
    if metadata[commit].strip() != revision.encode():
        raise ValueError("source archive has the wrong commit")
    return release_targets.parse(metadata.get(config, b""))


def verify(folder, product, tag, revision):
    if (not re.fullmatch(rf"v{NUMBER}\.{NUMBER}\.{NUMBER}", tag)
            or not re.fullmatch(r"[0-9a-f]{40}", revision)
            or product not in PRODUCTS):
        raise ValueError("invalid release identity")
    stem = f"{product}-{tag[1:]}"
    source = f"{stem}-source-vendored.tar.gz"
    targets = archived_targets(folder / source, stem, revision)
    expected = {source} | {f"{stem}-{target}.zip" for target in targets.values()}
    actual = {p.name for p in folder.iterdir()} - {"SHA256SUMS"}
    if actual != expected:
        raise ValueError(f"unexpected or missing artifacts: {sorted(actual ^ expected)}")
    hashes = {}
    for name in sorted(expected):
        path = folder / name
        regular(path)
        if name.endswith(".zip"):
            with zipfile.ZipFile(path) as archive:
                if archive.testzip() or archive.read("REVISION").decode().strip() != revision:
                    raise ValueError(f"damaged archive or wrong commit: {name}")
        hashes[name] = digest(path)
    manifest = folder / "SHA256SUMS"
    if manifest.exists():
        regular(manifest)
        if manifest.read_bytes() != sums(hashes):
            raise ValueError("packages changed after verification")
    else:
        with tempfile.TemporaryDirectory(dir=folder.parent) as staging:
            candidate = Path(staging) / manifest.name
            candidate.write_bytes(sums(hashes))
            candidate.replace(manifest)
    hashes[manifest.name] = digest(manifest)
    return source, hashes


def missing_assets(hashes, assets):
    missing = set(hashes)
    for asset in assets:
        name = asset["name"]
        if name in hashes:
            if asset["state"] != "uploaded" or asset["digest"] != "sha256:" + hashes[name]:
                raise ValueError(f"refusing to overwrite different asset: {name}")
            missing.remove(name)
    return sorted(missing)


def release_notes(product, body, targets=TARGETS):
    body = body.replace("Source release only. [Build instructions]", "[Build instructions]").strip()
    if "<!-- retroflux-packages -->" in body:
        return body
    instructions = ("Download the ZIP for your platform. It includes a libretro core and its `.info` file. "
                    "Use a matching libretro frontend.")
    if "linux-arm64" in targets:
        instructions += " Linux ARM64 (linux-arm64) requires AArch64 Linux with glibc 2.28 or newer."
    if "linux-armv7" in targets:
        instructions += " Linux ARM 32-bit (linux-armv7) targets ARMv7 hard-float devices such as the Miyoo Mini. Static checks only."
    if "android-arm64" in targets:
        instructions += " Android ARM64 packages are libraries, not APKs. Static checks only."
    if product == "retroflux-ng":
        instructions += "\n\n" + release_notices.NG_TERMS
    if product in ("retroflux-md", "retroflux-genesis"):
        instructions += ("\n\n**Non-commercial use only.** No sale or commercial use. Redistribute with "
                         "complete corresponding source and notices. See `LICENSE-Genesis-Plus-GX.txt`.")
    return (body + "\n\n<!-- retroflux-packages -->\n### Downloads\n\n" + instructions +
            "\n\nVerify downloads against `SHA256SUMS`. For complete source including locked "
            "dependencies and offline build instructions, use the **source-vendored.tar.gz** asset, "
            "not GitHub's automatic source links.\n")


def publish(folder, product, tag, revision, source, hashes):
    repo = os.environ["GITHUB_REPOSITORY"]
    if repo != f"nchapman/{product}":
        raise ValueError("wrong release repository")

    def gh(*args, **kwargs):
        try:
            return subprocess.check_output(["gh", *args], text=True, timeout=300, **kwargs)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("GitHub request timed out; retry the publication job") from exc

    def check_tag():
        remote = gh("api", f"repos/{repo}/commits/{tag}", "--jq", ".sha").strip()
        if remote != revision:
            raise ValueError("tag moved during the build")

    packages = {f"{product}-{tag[1:]}-{name}.zip": name for name in TARGETS}
    excluded = packages.keys() - hashes.keys()

    def release():
        result = json.loads(gh("release", "view", tag, "-R", repo, "--json", "assets,body,isDraft"))
        for asset in result["assets"]:
            if asset["name"] in excluded:
                raise ValueError(f"release contains excluded package: {asset['name']}")
        return result

    check_tag()
    existing = gh("api", "--paginate", f"repos/{repo}/releases", "--jq", ".[].tag_name")
    if tag not in existing.splitlines():
        # gh rejects --notes-from-tag with -R. The local checkout is the
        # packaging recipe, not necessarily the repository being released.
        ref = json.loads(gh("api", f"repos/{repo}/git/ref/tags/{tag}"))["object"]
        if ref["type"] == "tag":
            notes = json.loads(gh("api", f"repos/{repo}/git/tags/{ref['sha']}"))["message"]
        else:
            notes = json.loads(gh("api", f"repos/{repo}/git/commits/{revision}"))["message"]
        gh("release", "create", tag, "-R", repo, "--verify-tag", "--title", tag,
           "--notes-file", "-", "--draft", input=notes)
    current = release()
    missing = missing_assets(hashes, current["assets"])
    if source in missing:
        gh("release", "upload", tag, "-R", repo, str(folder / source))
        missing.remove(source)
    if missing:
        gh("release", "upload", tag, "-R", repo, *(str(folder / name) for name in missing))
    check_tag()
    updated = release()
    if missing_assets(hashes, updated["assets"]):
        raise ValueError("release upload incomplete")
    targets = {packages[file] for file in packages.keys() & hashes.keys()}
    notes = release_notes(product, updated["body"], targets)
    if updated["isDraft"] or notes.strip() != updated["body"].strip():
        gh("release", "edit", tag, "-R", repo, "--verify-tag", "--draft=false",
           "--notes-file", "-", input=notes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("verify", "publish"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("product")
    parser.add_argument("tag")
    parser.add_argument("revision")
    args = parser.parse_args()
    identity = args.folder, args.product, args.tag, args.revision
    archive, checksums = verify(*identity)
    if args.mode == "publish":
        publish(*identity, archive, checksums)
