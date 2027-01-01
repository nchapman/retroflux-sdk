"""Opt-in Linux Wayland smoke test. Only run a trusted RetroArch executable."""

import argparse
import fcntl
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
FRAME = 'video format=hardware width=16 height=8 pitch=0 duplicate=false'


class Api(NamedTuple):
    feature: str
    driver: str
    preferred: int
    tag: int
    version: str
    es: str = ''


# RetroArch 69a4f0e and 4e43908 runloop.c: the gl hint is desktop GL
# even on GLES builds. Only SET_HW_RENDER and the reset identify the API.
DESKTOP = (Api('gl', 'glcore', 3, 3, '3.3'), Api('vulkan', 'vulkan', 6, 6, '0.0'))
GLES = (
    Api('gles', 'gl', 1, 2, '0.0', '2.0'),
    Api('gles30', 'gl', 1, 4, '0.0', '3.0'),
    Api('gles31', 'gl', 1, 5, '3.1', '3.1'),
    Api('gles32', 'gl', 1, 5, '3.2', '3.2'),
)


def numbers(version):
    return tuple(map(int, version.split('.')))


def evidence(api, frames, trace, log):
    error = re.search(r'(?im)^.*(?:\[(?:ERR(?:OR)?|FATAL)\]|\berror:|panicked at|'
                      r'video: .*failed:|emulator step failed:).*$', log)
    if error:
        raise RuntimeError(error[0])
    if f'GET_PREFERRED_HW_RENDER, video driver: "{api.driver}"' not in log:
        raise RuntimeError(f'missing RetroArch driver {api.driver}')

    expected = [f'hardware preferred={api.preferred} flexible=true',
                f'hardware tag={api.tag} version={api.version} accepted=true']
    if api.driver == 'vulkan':
        # vulkan_common.c logs the selected GPU differently at the two pins.
        renderer = re.search(r'\[Vulkan\] Using GPU(?: #\d+)?: "([^"\n]+)"', log)
        interface = re.search(r'\[Vulkan\] Got HW context negotiation interface ([12])\.', log)
        if not interface:
            raise RuntimeError('missing Vulkan negotiation interface')
        expected.append(f'hardware negotiation version={interface[1]} accepted=true')
        version = interface[0]
    else:
        prefix = '[GL]' if api.es else '[GLCore]'
        if f'{prefix} Found GL context: "wayland"' not in log:
            raise RuntimeError(f'missing {prefix} Wayland context')
        renderer = re.search(re.escape(prefix) + r' Vendor: .+, Renderer: (.+)', log)
        label = 'OpenGL ES ' if api.es else ''
        gl = re.search(re.escape(f'{prefix} Version: {label}') + r'(\d+\.\d+).*', log)
        if not gl or numbers(gl[1]) < numbers(api.es or api.version):
            raise RuntimeError(f'missing or insufficient {prefix} version')
        version = gl[0]
        if api.es:
            reset = f'Pulse GLES {api.es}: actual {gl[1]}'
            if reset + ',' not in log:
                raise RuntimeError(f'missing reset: {reset}')
            version = reset
    if not renderer or re.search(r'llvmpipe|softpipe|swrast|lavapipe|swiftshader|software', renderer[1], re.I):
        raise RuntimeError('missing or software renderer')

    expected.append('content mode=none loaded=true')
    for index in range(frames):
        expected.extend((f'run frame={index}', FRAME))
    observed = [line for line in trace.splitlines()
                if line.startswith(('hardware ', 'content ', 'run ', 'video '))]
    if observed != expected:
        mismatch = next((got for got, want in zip(observed, expected) if got != want),
                        'unexpected event count')
        raise RuntimeError(f'Pulse trace mismatch ({observed.count(FRAME)}/{frames} hardware frames): {mismatch}')
    return f'{api.driver}: {renderer[1]} {version}; {expected[1]}; {frames} hardware frames'


def smoke(executable, api, frames, target, home):
    print(f'Pulse oracle,{api.feature} on {api.driver}', flush=True)
    subprocess.run(['cargo', 'build', '--release', '--locked', '--offline', '--target-dir', target,
                    '-p', 'retroflux-pulse-libretro', '--features', f'oracle,{api.feature}'],
                   cwd=ROOT, check=True, timeout=600)
    core = target / 'release/libretroflux_pulse_libretro.so'
    if not core.is_file():
        raise RuntimeError(f'missing release export: {core}')

    # Do not inherit paths to frontend state, X11, driver overrides or traces.
    home.mkdir()
    trace = home / 'pulse.trace'
    env = dict(HOME=str(home), PATH=os.defpath, RETROFLUX_TRACE=str(trace),
               XDG_RUNTIME_DIR=os.environ['XDG_RUNTIME_DIR'], WAYLAND_DISPLAY=os.environ['WAYLAND_DISPLAY'])
    for name in ('CONFIG', 'DATA', 'CACHE', 'STATE'):
        path = home / name.lower()
        path.mkdir()
        env[f'XDG_{name}_HOME'] = str(path)
    config = home / 'retroarch.cfg'
    context = 'vk_wayland' if api.driver == 'vulkan' else 'wayland'
    config.write_text(f'''video_driver = "{api.driver}"
video_context_driver = "{context}"
driver_switch_enable = "true"
video_threaded = "false"
video_shader_enable = "false"
video_font_enable = "false"
video_scale = "20"
menu_driver = "rgui"
rgui_show_start_screen = "false"
menu_enable_widgets = "false"
input_driver = "null"
input_joypad_driver = "null"
fastforward_frameskip = "false"
microphone_enable = "false"
audio_enable = "false"
audio_driver = "null"
pause_nonactive = "false"
config_save_on_exit = "false"
''')
    result = subprocess.run([executable, '--verbose', '--config', config, '--max-frames', str(frames),
                             '-L', core], cwd=home, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            errors='replace', timeout=60)
    try:
        result.check_returncode()
        print(evidence(api, frames, trace.read_text(), result.stdout), flush=True)
    except (OSError, RuntimeError, subprocess.CalledProcessError):
        print('\n'.join(result.stdout.splitlines()[-40:]), file=sys.stderr)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--desktop', type=Path, help='absolute trusted RetroArch path (glcore, vulkan)')
    group.add_argument('--gles', type=Path, help='absolute trusted RetroArch GLES path (gl, ES 2.0–3.2)')
    parser.add_argument('--frames', type=int, default=30, help='required hardware frames per API (default: 30)')
    args = parser.parse_args(argv)
    executable = args.desktop or args.gles
    if not executable.is_absolute() or not executable.is_file() or not os.access(executable, os.X_OK):
        parser.error('provide an absolute path to a trusted RetroArch executable')
    if not 1 <= args.frames <= 1000:
        parser.error('--frames must be between 1 and 1000')
    runtime = Path(os.getenv('XDG_RUNTIME_DIR', ''))
    display = os.getenv('WAYLAND_DISPLAY')
    if sys.platform != 'linux' or not runtime.is_absolute() or not display or not (runtime / display).is_socket():
        parser.error('requires Linux, XDG_RUNTIME_DIR and a live WAYLAND_DISPLAY socket')
    try:
        with (runtime / 'retroflux-gpu.lock').open('a') as lock, tempfile.TemporaryDirectory() as work:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError('graphics lock busy; retry when other graphics checks finish') from None
            for api in DESKTOP if args.desktop else GLES:
                smoke(executable, api, args.frames, Path(work) / 'target', Path(work) / api.feature)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f'RetroArch smoke failed: {exc}\n')


if __name__ == '__main__':
    main()
