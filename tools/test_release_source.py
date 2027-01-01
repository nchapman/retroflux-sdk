"""Offline tests for the public corresponding-source recipe."""

import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import release_source as recipe


class SourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name).resolve()
        self.src = self.out / "source"
        self.src.mkdir()

    def write(self, name, text):
        path = self.src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def tag(self):
        recipe.git(self.src, "init", "-q")
        recipe.git(self.src, "add", ".")
        identity = ("-c", "user.name=Test", "-c", "user.email=test@example.org")
        recipe.git(self.src, *identity, "commit", "-qm", "fixture", "--no-gpg-sign")
        recipe.git(self.src, *identity, "tag", "-a", "v1.2.3", "-m", "release", "--no-sign")
        return recipe.git(self.src, "rev-parse", "HEAD")

    def test_core_archive_uses_the_pinned_sdk_and_ignores_local_overrides(self):
        self.write(recipe.HEADER, "exact header\n")
        self.write("LICENSE", "SDK license\n")
        sdk = self.src
        rev = self.tag().decode().strip()
        pin = f"git+https://github.com/nchapman/retroflux-sdk.git?rev={rev}#{rev}"
        self.src = self.out / "core"
        self.write("Cargo.toml", '[workspace.package]\nversion="1.2.3"\n[package]\nname="retroflux-nes"')
        self.write("LICENSE", "core license\n")
        names = ("retroflux-nes", "retroflux-nes-libretro", "retroflux-sdk")
        self.write("Cargo.lock", ''.join(f'[[package]]\nname="{name}"\nversion="1.2.3"\n' for name in names)
                   + f'source="{pin}"\n')
        self.write(".gitignore", ".cargo/\n")
        revision = self.tag()
        self.write(".cargo/config.toml", "invalid local overrides")

        # Simulate Cargo's source replacement without fetching a remote repository.
        def cargo(root, home, command, *args):
            vendor = root / "vendor"
            if command == "vendor":
                (vendor / "retroflux-libretro-sys").mkdir(parents=True)
                (vendor / "retroflux-libretro-sys/libretro.h").write_bytes((sdk / recipe.HEADER).read_bytes())
                (vendor / "retroflux-sdk").mkdir()
                (vendor / "retroflux-sdk/.cargo-checksum.json").write_text('{"files":{}}')
                return b"# vendored\n"
            self.assertEqual(command, "metadata")
            crates = vendor if "--frozen" in args else sdk / "crates"
            packages = [dict(name=name, version="1.2.3", source=None, manifest_path=str(root / "Cargo.toml"))
                        for name in names[:2]]
            packages.append(dict(name="retroflux-sdk", version="1.2.3", source=pin, license="MIT",
                                 manifest_path=str(crates / "retroflux-sdk/Cargo.toml")))
            return json.dumps({"packages": packages}).encode()

        with patch.object(recipe, "cargo", side_effect=cargo):
            archive = recipe.build(self.src, self.out, "retroflux-nes", "1.2.3")
        self.assertEqual(archive.name, "retroflux-nes-1.2.3-source-vendored.tar.gz")
        with tarfile.open(archive) as tar:
            self.assertTrue(all(m.isfile() and m.name.startswith("retroflux-nes-1.2.3/") for m in tar))
            tar.extractall(self.out, filter="data")
        root = self.out / "retroflux-nes-1.2.3"
        self.assertEqual((root / "REVISION").read_bytes(), revision)
        self.assertNotIn("overrides", (root / ".cargo/config.toml").read_text())
        self.assertEqual((root / "notices/retroflux/LICENSE").read_bytes(), b"SDK license\n")
        self.assertIn("notices/retroflux/LICENSE", (root / "notices/DEPENDENCIES.txt").read_text())
        self.assertEqual((root / "vendor/retroflux-libretro-sys/libretro.h").read_bytes(), b"exact header\n")
        self.assertIn("--frozen --release --lib -p retroflux-nes-libretro", (root / "REBUILD.txt").read_text())
        with self.assertRaisesRegex(ValueError, "already exists"):
            recipe.build(self.src, self.out, "retroflux-nes", "1.2.3")

    def test_tracked_private_and_dirty_inputs_fail_before_vendoring(self):
        self.write("profile.local.toml", "private")
        self.tag()
        with self.assertRaisesRegex(ValueError, "private"):
            recipe.build(self.src, self.out, "retroflux-psx", "1.2.3")
        self.write("untracked", "dirty")
        with self.assertRaisesRegex(ValueError, "clean worktree"):
            recipe.build(self.src, self.out, "retroflux-psx", "1.2.3")
        self.assertFalse(list(self.out.glob("*.tar.gz")))

    def test_dc_and_ng_reject_tracked_guest_media_before_vendoring(self):
        for product, name in (("retroflux-dc", "card.vmu"), ("retroflux-ng", "backup.nvram")):
            self.src = self.out / product
            self.write(name, "private")
            self.tag()
            with self.subTest(product=product), self.assertRaisesRegex(ValueError, "private"):
                recipe.build(self.src, self.out, product, "1.2.3")

    def test_release_config_cannot_be_aliased_on_another_build_host(self):
        self.write("Retroflux.toml", '[release]\nexclude_targets=["linux-armv7"]')
        self.tag()
        with self.assertRaisesRegex(ValueError, "canonical retroflux.toml"):
            recipe.build(self.src, self.out, "retroflux-psx", "1.2.3")

    def test_tracked_compressed_games_fail(self):
        self.write("Game.nes.zst", "private")
        self.tag()
        with self.assertRaisesRegex(ValueError, "private"):
            recipe.build(self.src, self.out, "retroflux-psx", "1.2.3")

    def test_product_version_and_exact_sdk_pin_are_checked(self):
        self.write("Cargo.toml", '[workspace.package]\nversion="1.2.3"\n[package]\nname="retroflux-psx"')
        rev = "a" * 40
        lock = ''.join(f'[[package]]\nname="{p}"\nversion="1.2.3"\n'
                       for p in ("retroflux-psx", "retroflux-psx-libretro", "retroflux-sdk"))
        lock += f'source="git+https://github.com/nchapman/retroflux.git?rev={rev}#{rev}"\n'
        for repo in ("retroflux", "retroflux-sdk"):
            with self.subTest(repo=repo):
                self.write("Cargo.lock", lock.replace("retroflux.git", repo + ".git"))
                recipe.locked(self.src, "retroflux-psx", "1.2.3")
        with self.assertRaisesRegex(ValueError, "product"):
            recipe.locked(self.src, "retroflux-nes", "1.2.3")
        with self.assertRaisesRegex(ValueError, "version"):
            recipe.locked(self.src, "retroflux-psx", "1.2.4")
        mixed = lock + ('[[package]]\nname="retroflux-core"\nversion="1.2.3"\n'
                        f'source="git+https://github.com/nchapman/retroflux-sdk.git?rev={rev}#{rev}"\n')
        self.write("Cargo.lock", mixed)
        with self.assertRaisesRegex(ValueError, "one SDK pin"):
            recipe.locked(self.src, "retroflux-psx", "1.2.3")
        for bad in (lock.replace(f"#{rev}", "#" + "b" * 40), lock.replace("https://github.com", "file:///tmp"),
                    lock.replace("retroflux.git", "retroflux-nes.git")):
            self.write("Cargo.lock", bad)
            with self.assertRaisesRegex(ValueError, "unpinned"):
                recipe.locked(self.src, "retroflux-psx", "1.2.3")

    def test_stats_alloc_notice_is_limited_to_the_reviewed_mit_release(self):
        self.write("vendor/stats_alloc/Cargo.toml", "")
        self.write("vendor/stats_alloc/.cargo-checksum.json", '{"files":{}}')
        (self.src / "notices").mkdir()
        pkg = {"source": recipe.REGISTRY, "name": "stats_alloc", "license": "MIT",
               "version": "0.1.10", "manifest_path": str(self.src / "vendor/stats_alloc/Cargo.toml")}
        recipe.notices(self.src, [pkg])
        index = (self.src / "notices/DEPENDENCIES.txt").read_text()
        self.assertIn("stats_alloc\t0.1.10\tMIT\tnotices/LICENSE-stats_alloc", index)
        notice = (self.src / "notices/LICENSE-stats_alloc").read_text()
        self.assertIn("Marcus Griep", notice)
        self.assertIn("Permission is hereby granted", notice)
        for change in ({"version": "0.1.11"}, {"license": "ISC"}):
            with self.assertRaisesRegex(ValueError, "missing license text"):
                recipe.notices(self.src, [dict(pkg, **change)])

    def test_unknown_missing_or_changed_dependency_notice_fails(self):
        self.write("vendor/test/Cargo.toml", "")
        self.write("vendor/test/.cargo-checksum.json", '{"files":{}}')
        pkg = {"source": recipe.REGISTRY, "name": "test", "license": "MIT",
               "manifest_path": str(self.src / "vendor/test/Cargo.toml")}
        with self.assertRaisesRegex(ValueError, "missing license text"):
            recipe.notices(self.src, [pkg])
        with patch.object(subprocess, "check_output", return_value=b"changed"):
            with self.assertRaisesRegex(ValueError, "unreviewed license"):
                recipe.upstream_license("org/repo", "a" * 40, "LICENSE", "0" * 64)

    def test_missing_or_changed_vendored_file_fails_despite_valid_manifest(self):
        self.write("vendor/test/.cargo-checksum.json", '{"files":{"src/lib.rs":"' + "0" * 64 + '"}}')
        with self.assertRaises(FileNotFoundError):
            recipe.verify_crate(self.src / "vendor/test")
        self.write("vendor/test/src/lib.rs", "changed")
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            recipe.verify_crate(self.src / "vendor/test")

    def test_bzip2_public_wasmtime_command_is_not_a_local_path_on_hosted_runners(self):
        runner = Path("/home") / "runner"
        workflow = "vendor/bzip2/.github/workflows/main.yml"
        command = f"{runner}/.wasmtime/bin/wasmtime --version\n"
        self.write(workflow, command)
        archive = self.out / "source.tar.gz"
        with patch.object(Path, "home", return_value=runner):
            recipe.pack(self.src, archive, self.out / "checkout")
            with tarfile.open(archive) as tar:
                self.assertEqual(tar.extractfile("source/" + workflow).read(), command.encode())
            self.write(workflow, command + f"{runner}/work/private\n")
            with self.assertRaisesRegex(ValueError, "private path"):
                recipe.pack(self.src, self.out / "bad.tar.gz", self.out / "checkout")
            self.write(workflow, command)
            self.write("vendor/other/script", command)
            with self.assertRaisesRegex(ValueError, "private path"):
                recipe.pack(self.src, self.out / "other.tar.gz", self.out / "checkout")

    def test_sdk_pgo_tests_pass_source_privacy_check(self):
        self.write("tools/test_pgo.py", Path(__file__).with_name("test_pgo.py").read_text(encoding="utf-8"))
        recipe.pack(self.src, self.out / "sdk.tar.gz", self.out / "checkout")

    def test_excluded_targets_do_not_supply_pgo_or_rebuild_commands(self):
        self.write("retroflux.toml", '[release]\nexclude_targets=["linux-armv7","android-arm64","macos-arm64"]')
        self.write("libretro/pgo-armv7.txt.gz", "profile")
        with self.assertRaisesRegex(ValueError, "no play profile"):
            recipe.add_instructions(self.src, "retroflux-dc", use_pgo=True)
        self.write("libretro/pgo-aarch64.txt.gz", "profile")
        recipe.add_instructions(self.src, "retroflux-dc", use_pgo=True)
        text = (self.src / "REBUILD.txt").read_text()
        self.assertIn("aarch64-unknown-linux-gnu", text)
        for value in ("MIYOO_SDK", "android", "apple-darwin"):
            self.assertNotIn(value, text)

    def test_opt_in_requires_a_profile(self):
        with self.assertRaisesRegex(ValueError, "no play profile"):
            recipe.add_instructions(self.src, "retroflux-psx", use_pgo=True)

    def test_opt_in_rejects_profiles_that_no_release_target_uses(self):
        self.write("libretro/pgo-riscv64.txt.gz", "profile")
        with self.assertRaisesRegex(ValueError, "no play profile.*release target"):
            recipe.add_instructions(self.src, "retroflux-nes", use_pgo=True)
        self.assertFalse((self.src / "REBUILD.txt").exists())

    def test_profile_aliases_are_rejected_before_extraction_can_collapse_names(self):
        # A checkout on this host might not be able to hold both entries.
        canonical = "libretro/pgo-x86_64.txt.gz"
        for alias in ("libretro/pgo-X86_64.txt.gz", "Libretro/pgo-x86_64.txt.gz",
                      "libretro./pgo-x86_64.txt.gz", "libretro /pgo-x86_64.txt.gz",
                      "libretro/pgo-x86_64.txt.gz.", r"libretro\pgo-x86_64.txt.gz"):
            with self.subTest(alias=alias), self.assertRaisesRegex(ValueError, "noncanonical play profile"):
                recipe.validate_profile_names([canonical, alias])

    def test_opt_in_rejects_ambiguous_profile_spelling_before_vendoring(self):
        for i, (fallback, ambiguous) in enumerate((
            ("libretro/pgo.txt.gz", "libretro/pgo-X86_64.txt.gz"),
            ("libretro/pgo-x86_64.txt.gz", "libretro/pgo-x86_64-unknown-Linux-gnu.txt.gz"),
            ("libretro/pgo-x86_64.txt.gz", "libretro/PGO.TXT.GZ"),
        )):
            with self.subTest(ambiguous=ambiguous):
                output = self.out / f"dist-{i}"
                output.mkdir()
                self.src = self.out / f"core-{i}"
                self.write("LICENSE", "core license")
                self.write(fallback, "profile")
                self.write(ambiguous, "other")
                self.tag()
                with patch.object(recipe, "vendor") as vendor:
                    with self.assertRaisesRegex(ValueError, "noncanonical play profile"):
                        recipe.build(self.src, output, "retroflux-nes", "1.2.3", use_pgo=True)
                    vendor.assert_not_called()
                self.assertFalse(list(output.iterdir()))

    def test_a_profiled_core_is_archived_with_its_build_tool(self):
        recipe.add_instructions(self.src, "retroflux-psx")
        self.assertIn("cargo build", (self.src / "REBUILD.txt").read_text())
        self.assertFalse((self.src / "pgo").exists())
        self.write("libretro/pgo-armv7-unknown-linux-gnueabihf.txt.gz", "profile")
        recipe.add_instructions(self.src, "retroflux-psx")
        self.assertIn("cargo build", (self.src / "REBUILD.txt").read_text())
        self.assertFalse((self.src / "pgo").exists())
        recipe.add_instructions(self.src, "retroflux-psx", use_pgo=True)
        self.assertIn("python3 pgo/pgo.py build", (self.src / "REBUILD.txt").read_text())
        help_text = subprocess.check_output([sys.executable, "-B", "pgo/pgo.py", "--help"], cwd=self.src, text=True)
        self.assertIn("record", help_text)

    def test_rebuild_scope(self):
        for product in recipe.PRODUCTS:
            text = recipe.rebuild(product)
            self.assertNotIn("--features", text)
            self.assertIn(f"--lib -p {product}-libretro --target aarch64-linux-android", text)
            self.assertIn("aarch64-linux-android24-clang", text)
            self.assertIn("max-page-size=16384", text)
            profiled = recipe.rebuild(product, profiled=True)
            self.assertIn("python3 pgo/pgo.py build --target aarch64-linux-android", profiled)
            self.assertNotIn("cargo build", profiled)
        for version in ("v1.2.3", "1.2.3-rc.1", "1.2.3+dev", "1.2.03"):
            with self.assertRaisesRegex(ValueError, "stable version"):
                recipe.build(self.src, self.out, "retroflux-nes", version)


if __name__ == "__main__":
    unittest.main()
