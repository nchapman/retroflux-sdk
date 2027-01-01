"""Offline RetroArch smoke tests. No frontend, build or graphics device required."""

import contextlib
import importlib.util
import io
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('sdk_retroarch', Path(__file__).with_name('sdk-retroarch.py'))
sdk_retroarch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sdk_retroarch)

GL, VK = sdk_retroarch.DESKTOP
ES20, ES30, ES31, ES32 = sdk_retroarch.GLES
FRAME = 'video format=hardware width=16 height=8 pitch=0 duplicate=false'


def sample(api):
    driver, preferred, tag, version, tier = {
        GL: ('glcore', 3, 3, '3.3', ''), VK: ('vulkan', 6, 6, '0.0', ''),
        ES20: ('gl', 1, 2, '0.0', '2.0'), ES30: ('gl', 1, 4, '0.0', '3.0'),
        ES31: ('gl', 1, 5, '3.1', '3.1'), ES32: ('gl', 1, 5, '3.2', '3.2'),
    }[api]
    trace = [f'hardware preferred={preferred} flexible=true',
             f'hardware tag={tag} version={version} accepted=true']
    log = f'[INFO] [Environ] GET_PREFERRED_HW_RENDER, video driver: "{driver}"...\n'
    if api == VK:
        trace.append('hardware negotiation version=2 accepted=true')
        log += '[Vulkan] Got HW context negotiation interface 2.\n[Vulkan] Using GPU #0: "Intel".\n'
    else:
        prefix = '[GL]' if tier else '[GLCore]'
        log += (f'{prefix} Found GL context: "wayland".\n{prefix} Vendor: Intel, Renderer: Intel Xe.\n'
                f'{prefix} Version: ' + ('OpenGL ES 3.2' if tier else '4.6 (Core Profile)') + ' Mesa.\n')
        if tier:
            log += f'Pulse GLES {tier}: actual 3.2, OpenGL ES 3.2 Mesa\n'
    trace.extend(['content mode=none loaded=true', 'run frame=0', 'poll', FRAME, 'run frame=1', FRAME])
    return '\n'.join(trace), log


class EvidenceTests(unittest.TestCase):
    def test_all_tiers_and_both_vulkan_log_formats(self):
        for api in (GL, VK, ES20, ES30, ES31, ES32):
            with self.subTest(api=api):
                self.assertIn('2 hardware frames', sdk_retroarch.evidence(api, 2, *sample(api)))
        trace, log = sample(VK)
        self.assertIn('Intel', sdk_retroarch.evidence(VK, 2, trace, log.replace('GPU #0:', 'GPU:')))

    def test_fail_closed_on_trace_mismatch(self):
        trace, log = sample(ES31)
        for bad in ('', trace.replace('accepted=true', 'accepted=false'), trace.replace('tag=5', 'tag=4'),
                    trace.replace('version=3.1', 'version=3.2'), trace.replace('mode=none', 'mode=path'),
                    trace.replace('hardware width', 'rgb565 width', 1), trace.replace(FRAME, ''),
                    trace.replace(FRAME, '', 1), trace.replace('duplicate=false', 'duplicate=true'),
                    trace.replace('frame=1', 'frame=0'), trace + '\n' + FRAME):
            with self.subTest(trace=bad), self.assertRaises(RuntimeError):
                sdk_retroarch.evidence(ES31, 2, bad, log)

    def test_driver_reset_interface_and_errors(self):
        for api, old, new in [
            (GL, 'glcore', 'gl'), (GL, 'GLCore', 'GL'), (GL, 'wayland', 'x11'),
            (GL, 'Intel Xe', 'llvmpipe'), (GL, '4.6', '3.1'), (ES20, 'Pulse GLES', ''),
            (ES32, 'actual 3.2', 'actual 3.1'), (ES32, '3.2 Mesa', '3.1 Mesa'),
            (VK, 'Using GPU', 'Found GPU'), (VK, 'Intel', 'lavapipe'), (VK, 'interface 2', 'interface 1'),
            (GL, 'Mesa', '[ERROR] menu'), (GL, 'Mesa', 'video: Gl context destroy failed: oops'),
            (VK, 'Intel', '[ERR] failure'), (VK, 'Intel', 'emulator step failed: oops'),
        ]:
            trace, log = sample(api)
            with self.subTest(change=new), self.assertRaises(RuntimeError):
                sdk_retroarch.evidence(api, 2, trace, log.replace(old, new))


class ControlTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        runtime = stack.enter_context(tempfile.TemporaryDirectory())
        sock = stack.enter_context(socket.socket(socket.AF_UNIX))
        sock.bind(str(Path(runtime) / 'wayland-test'))
        self.runtime = runtime
        stack.enter_context(patch.dict(os.environ, XDG_RUNTIME_DIR=runtime, WAYLAND_DISPLAY='wayland-test',
                                      DISPLAY=':0', RETROFLUX_TRACE='/never/use', XDG_CONFIG_HOME='/never/use'))
        stack.enter_context(patch.object(sys, 'platform', 'linux'))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.run = stack.enter_context(patch.object(subprocess, 'run', side_effect=self.process))
        self.homes = []
        self.features = []
        self.status = 0

    def process(self, cmd, **kwargs):
        self.assertGreater(kwargs['timeout'], 0)
        if cmd[0] == 'cargo':
            self.assertEqual(kwargs['cwd'], sdk_retroarch.ROOT)
            self.assertEqual(cmd[1:5], ['build', '--release', '--locked', '--offline'])
            self.assertEqual(cmd[cmd.index('-p') + 1], 'retroflux-pulse-libretro')
            self.features.append(cmd[cmd.index('--features') + 1])
            self.core = cmd[cmd.index('--target-dir') + 1] / 'release/libretroflux_pulse_libretro.so'
            self.core.parent.mkdir(parents=True, exist_ok=True)
            self.core.touch()
            return subprocess.CompletedProcess(cmd, 0)
        env, home = kwargs['env'], kwargs['cwd']
        self.assertEqual(cmd, [Path(sys.executable), '--verbose', '--config', home / 'retroarch.cfg',
                               '--max-frames', '2', '-L', self.core])
        self.assertNotIn(home, self.homes)
        self.homes.append(home)
        self.assertEqual(env['HOME'], str(home))
        self.assertEqual(env['XDG_RUNTIME_DIR'], self.runtime)
        self.assertEqual(env['WAYLAND_DISPLAY'], 'wayland-test')
        self.assertNotIn('DISPLAY', env)
        for name in ('CONFIG', 'CACHE', 'STATE', 'DATA'):
            self.assertEqual(Path(env[f'XDG_{name}_HOME']).parent, home)
        api = next(api for api in (*sdk_retroarch.DESKTOP, *sdk_retroarch.GLES)
                   if 'oracle,' + api.feature == self.features[-1])
        self.assertIn(f'video_driver = "{api.driver}"', cmd[3].read_text())
        trace, log = sample(api)
        self.assertEqual(Path(env['RETROFLUX_TRACE']).parent, home)
        Path(env['RETROFLUX_TRACE']).write_text(trace)
        if self.status == 'timeout':
            raise subprocess.TimeoutExpired(cmd, 60)
        return subprocess.CompletedProcess(cmd, self.status, log)

    def test_isolated_runs(self):
        for flag, features in [('--desktop', ['gl', 'vulkan']), ('--gles', ['gles', 'gles30', 'gles31', 'gles32'])]:
            self.features.clear()
            sdk_retroarch.main([flag, sys.executable, '--frames', '2'])
            self.assertEqual(self.features, ['oracle,' + feature for feature in features])
            self.assertFalse(any(home.exists() for home in self.homes))
            self.assertFalse(self.core.exists())

    def test_crash_failure_timeout_stop_even_with_valid_trace(self):
        for status in (-11, 1, 'timeout'):
            self.status = status
            self.run.reset_mock()
            with self.subTest(status=status), self.assertRaises(SystemExit) as caught:
                sdk_retroarch.main(['--gles', sys.executable, '--frames', '2'])
            self.assertEqual(caught.exception.code, 1)
            self.assertEqual(self.run.call_count, 2)
            self.assertFalse(self.homes[-1].exists())

    def test_graphics_lock_and_build_failure_prevent_launch(self):
        with patch.object(sdk_retroarch.fcntl, 'flock', side_effect=BlockingIOError), self.assertRaises(SystemExit):
            sdk_retroarch.main(['--desktop', sys.executable])
        self.run.assert_not_called()
        self.run.side_effect = subprocess.CalledProcessError(1, 'cargo')
        with self.assertRaises(SystemExit):
            sdk_retroarch.main(['--desktop', sys.executable])
        self.assertEqual(self.run.call_count, 1)

    def test_reject_invalid_input_before_build(self):
        args = ['--desktop', sys.executable]
        for argv in ([], ['--gles', 'retroarch'], ['--gles', self.runtime], args + ['--frames', '0'],
                     args + ['--gles', sys.executable], args + ['--core', 'private.so']):
            with self.subTest(argv=argv), self.assertRaises(SystemExit):
                sdk_retroarch.main(argv)
        with patch.dict(os.environ, WAYLAND_DISPLAY=''), self.assertRaises(SystemExit):
            sdk_retroarch.main(args)
        self.run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
