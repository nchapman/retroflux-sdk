"""Offline checks for libretro core build helpers."""

import subprocess
import sys
import tempfile
import unittest

import build_binaries as builder


class BuildTests(unittest.TestCase):
    def test_stalled_tool_has_a_deadline(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(subprocess.TimeoutExpired):
                builder.run(sys.executable, "-c", "import threading; threading.Event().wait(5)",
                            cwd=tmp, timeout=0.1)

    def test_snes_probe_has_the_cartridge_extension_used_by_the_core(self):
        self.assertEqual(builder.probe_name("snes"), "conformance.sfc")
        for port in ("gb", "gba", "nes"):
            self.assertEqual(builder.probe_name(port), f"conformance.{port}")

    def test_android_requires_defined_text_symbols_not_names_alone(self):
        symbols = "".join(f"0000000000001000 T retro_{name}\n" for name in builder.EXPORTS)
        builder.check_exports(symbols)
        for kind in ("U", "D", "t"):
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, "retro_run"):
                builder.check_exports(symbols.replace(" T retro_run", f" {kind} retro_run"))


if __name__ == "__main__":
    unittest.main()
