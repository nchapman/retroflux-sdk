"""Run one trusted RetroArch nightly in a fresh portable macOS installation."""

import hashlib
import os
import pwd
from pathlib import Path
import re
import select
import subprocess
import tempfile
import time
from contextlib import contextmanager


NIGHTLY_SHA256 = 'cc4421b8fc7243e4da372015599552b81de62253903f6d02e14ca310a61ecb46'


class Frontend:
    def __init__(self, process, home):
        self.process = process
        self.home = home
        self.buffer = b''
        self.deadline = time.monotonic() + 90

    def send(self, command):
        self.process.stdin.write((command + '\n').encode('ascii'))
        self.process.stdin.flush()

    def reply(self, pattern, *, bare=False):
        # 26292d0e9 command_reply_done sends the successful slot and rewind
        # messages without LF. Only accept these with an unambiguous terminator.
        end = min(self.deadline, time.monotonic() + 15)
        for _ in range(256):
            first, sep, rest = self.buffer.partition(b'\n')
            if len(self.buffer) > 65536:
                raise RuntimeError('oversize command reply')
            if sep or bare:
                line = first.decode(errors='replace')
                match = re.fullmatch(pattern, line)
                if match:
                    self.buffer = rest
                    return match
                if sep:
                    self.buffer = rest
                    if not line or line.startswith(('[INFO]', '[WARN]')):
                        continue
                    raise RuntimeError(f'expected {pattern}, got {line[:200]!r}')
            if b' ERROR ' in first:
                raise RuntimeError(first[:200].decode(errors='replace'))
            timeout = end - time.monotonic()
            if timeout <= 0 or not select.select([self.process.stdout], [], [], timeout)[0]:
                raise RuntimeError(f'timeout waiting for {pattern}: {first[:120]!r}')
            data = os.read(self.process.stdout.fileno(), 4096)
            if not data:
                raise RuntimeError(f'frontend closed stdout waiting for {pattern}')
            self.buffer += data
        raise RuntimeError('too many command fragments')

    def expect(self, command, pattern=None, *, bare=False):
        self.send(command)
        return self.reply(pattern or re.escape(command), bare=bare)

    def run(self, frames):
        self.expect(f'RUN_FRAMES {frames}')

    def read(self, address, count):
        result = self.expect(f'READ_CORE_MEMORY {address:x} {count}',
                             rf'READ_CORE_MEMORY {address:x}((?: [\da-fA-F]{{2}}){{{count}}})')
        return bytes.fromhex(result[1])

    def write(self, address, value):
        self.expect(f'WRITE_CORE_MEMORY {address:x} {value:02x}', f'WRITE_CORE_MEMORY {address:x} 1')

    def slot(self, action):
        self.expect(f'{action}_STATE_SLOT 1', bare=True)
        if action == 'SAVE':
            files = list((self.home / 'savestate_directory').rglob('*.state1'))
            if len(files) != 1 or not files[0].stat().st_size:
                raise RuntimeError('expected one nonempty slot 1 state')


def configure(home, settings):
    config = dict(video_driver='null', audio_driver='null', input_driver='null',
                  input_joypad_driver='null', audio_enable=False, microphone_enable=False,
                  video_threaded=False, video_vsync=False, video_scale=1,
                  stdin_cmd_enable=True, network_cmd_enable=False, network_remote_enable=False,
                  config_save_on_exit=False, history_list_enable=False, menu_show_start_screen=False,
                  pause_nonactive=False, auto_overrides_enable=False, auto_remaps_enable=False,
                  cheevos_enable=False, netplay_public_announce=False, netplay_nat_traversal=False,
                  savestate_auto_load=False, savestate_auto_save=False, rewind_enable=False,
                  rewind_granularity=1, rewind_buffer_size=64, run_ahead_enabled=False,
                  run_ahead_secondary_instance=False, preemptive_frames_enable=False,
                  game_specific_options=False, video_shader_enable=False, discord_enable=False,
                  quit_press_twice=False, menu_enable_widgets=False, accessibility_enable=False)
    for key in ('savefile_directory', 'savestate_directory', 'system_directory',
                'cheat_database_path', 'playlist_directory', 'log_dir', 'rgui_config_directory',
                'input_remapping_directory', 'libretro_info_path', 'libretro_directory'):
        config[key] = home / key
        config[key].mkdir()
    config['cheat_user_path'] = config['cheat_database_path']
    config['core_options_path'] = home / 'options.cfg'
    config.update(settings)
    path = home / 'retroarch.cfg'
    path.write_text(''.join(f'{key} = "{str(v).lower() if isinstance(v, bool) else v}"\n'
                            for key, v in config.items()))
    return path


def environment(home):
    env = dict(HOME=str(home), CFFIXED_USER_HOME=str(home), TMPDIR=str(home) + '/',
               PATH='/usr/bin:/bin', LANG='en_US.UTF-8')
    for kind in ('CONFIG', 'DATA', 'CACHE', 'STATE'):
        path = home / kind.lower() / 'xdg'
        path.mkdir(parents=True)
        env[f'XDG_{kind}_HOME'] = str(path)
    return env


OFFLINE = '''(deny network-outbound (remote ip "*:*"))
             (deny network-bind (local ip "*:*"))'''


def sandbox(home, network=OFFLINE):
    # The Cocoa frontend can look up the real home independently of HOME.
    try:
        account = Path(pwd.getpwuid(os.getuid()).pw_dir)
    except KeyError as exc:
        raise RuntimeError('cannot determine account home') from exc
    if not account.is_absolute():
        raise RuntimeError('invalid account home')
    return ['/usr/bin/sandbox-exec', '-D', f'WORK={home}', '-D', f'USER_HOME={account.resolve()}',
            '-D', f'ENV_HOME={Path.home().resolve()}', '-p', f'''
        (version 1)(allow default)
        {network}
        (deny file-read* (subpath (param "USER_HOME")) (subpath (param "ENV_HOME")))
        (deny file-write* (require-all (require-not (subpath (param "WORK")))
                                       (require-not (subpath "/dev"))))''']


@contextmanager
def start(app, core, content, *, settings=None, prepare=None):
    with tempfile.TemporaryDirectory(prefix='retroflux-', dir='/private/tmp') as tmp:
        home = Path(tmp)
        bundle = home / 'RetroArch.app'
        subprocess.run(['/usr/bin/ditto', app, bundle], check=True, timeout=60)
        exe = bundle / 'Contents/MacOS/RetroArch'
        with exe.open('rb') as f:
            actual = hashlib.file_digest(f, 'sha256').hexdigest()
        if actual != NIGHTLY_SHA256:
            raise RuntimeError(f'unexpected staged RetroArch SHA-256: {actual}')
        (home / 'portable.txt').touch()
        library = home / 'pilot_libretro.dylib'
        library.write_bytes(core)
        config = configure(home, settings or {})
        env = environment(home)
        args = [exe, '-v', '--log-file', home / 'retroarch.log',
                '-c', config, '-L', library]
        if content is not None:
            suffix, data = content
            path = home / ('probe.' + suffix)
            path.write_bytes(data)
            args.append(path)
        if prepare:
            prepare(home, env)
        with (home / 'stderr').open('wb') as err, subprocess.Popen(
                sandbox(home) + args, cwd=home, env=env, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=err) as process:
            session = Frontend(process, home)
            try:
                yield session
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                tail = []
                for file in (home / 'retroarch.log', home / 'stderr'):
                    if file.exists():
                        with file.open('rb') as f:
                            f.seek(max(0, file.stat().st_size - 1500))
                            tail.append(f.read(1500).decode(errors='replace'))
                raise RuntimeError(f'{exc}\n' + '\n'.join(tail)) from exc
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()


@contextmanager
def launch(app, core, content, *, settings=None, prepare=None):
    with start(app, core, content, settings=settings, prepare=prepare) as session:
        session.expect('VERSION', r'[0-9.]+')
        yield session
        session.send('QUIT')
        status = session.process.wait(timeout=8)
        if status:
            raise RuntimeError(f'RetroArch exited {status}')
