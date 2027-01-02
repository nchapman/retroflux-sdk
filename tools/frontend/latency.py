"""Qualify RetroArch's two-frame latency modes against retained execution."""

from collections import Counter
from pathlib import Path
import subprocess
import tempfile

from .checks import require, warmup
from .session import launch


def build(wrapper):
    source = Path(__file__).with_name('trace.c')
    headers = source.parents[2] / 'crates/retroflux-libretro-sys'
    subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-dynamiclib',
                    '-I', headers, source, '-o', wrapper], check=True, timeout=30)


def verify_frame(mode, lines, instances, before, mask, edge):
    # RetroArch 26292d0e9 runahead.c: two frames ahead, or rewind two
    # frames and replace them on an input edge. State detail is the SDK's
    # GET_SAVESTATE_CONTEXT reply (1: same instance, 2: same binary).
    retained = ('retained', 0, 1, mask)
    ahead = [('speculative', 1, 2, mask), ('speculative', 2, 3, mask)]
    if mode == 'baseline':
        expected = [retained]
    elif mode == 'single':
        expected = [retained, ('save', 1, 1, 1), *ahead, ('restore', 3, 1, 1)]
    elif mode == 'secondary':
        # A forced dirty input resynchronizes even on an unchanged mask.
        if edge or len(lines) != 2:
            expected = [retained, ('save', 1, 1, 2), ('restore', 2, 1, 2), *ahead]
        else:
            expected = [retained, ahead[-1]]
    elif mode == 'preemptive':
        expected = [('save', 0, 0, 1), retained]
        if edge:
            expected = [('restore', 0, -2, 1), ('replay', -2, -1, mask),
                        ('save', -1, -1, 1), ('replay', -1, 0, mask), *expected]
    else:
        raise ValueError(mode)

    require(len(lines), len(expected), f'{mode} trace length')
    for line, (action, start, end, detail) in zip(lines, expected):
        fields = line.split()
        require(len(fields), 6, f'{mode} event field count')
        run, ram, *event = fields
        require(event, [action, str((before + start) % 256), str((before + end) % 256),
                        str(detail)], f'{mode} event (action, counter before/after, mask or context)')
        shadow = mode == 'secondary' and action in ('restore', 'speculative')
        identity = instances.setdefault(shadow, (run, ram))
        require((run, ram), identity, f'{mode} core identity')
        if shadow and (run == instances[False][0] or ram == instances[False][1]):
            raise RuntimeError('secondary must have independent code and RAM')
    return Counter(action for action, *_ in expected)


def measure(app, wrapper, core, pilot, mode):
    def prepare(home, env):
        for role in ('primary', 'secondary'):
            path = home / f'{role}.dylib'
            path.write_bytes(core)
            env['TRACE_' + role.upper()] = str(path)
        env.update(TRACE_WRAPPER=str(home / 'pilot_libretro.dylib'), TRACE_LOG=str(home / 'trace'),
                   TRACE_OFFSET=str((pilot.address & 0xfff) + 2))
        if pilot.ext != 'nes':
            (home / 'options.cfg').write_text('retroflux_gb_mix_frames = "Disabled"\n')

    settings = dict(run_ahead_frames=2, run_ahead_enabled=mode in ('single', 'secondary'),
                    run_ahead_secondary_instance=mode == 'secondary',
                    preemptive_frames_enable=mode == 'preemptive')
    with launch(app, wrapper, pilot.content(), settings=settings, prepare=prepare) as ra:
        warmup(ra, pilot, frames=30)
        if pilot.ext != 'nes':
            ra.expect('GET_CORE_OPTION retroflux_gb_mix_frames',
                      r'retroflux_gb_mix_frames\tDisabled\t[^\t]*\t[^\t]+')
        ra.write(pilot.address, 0x5a)
        ra.run(8)  # Replace preemptive history from before the mailbox write.
        before = ra.read(pilot.address, 3)[2]
        counts = Counter()
        instances = {}
        deltas = []
        with (ra.home / 'trace').open() as log:
            log.seek(0, 2)  # Ignore startup, including the asynchronous secondary copy.
            for down in (1, 0):
                ra.expect(f'SET_INPUT 1 a {down}', '1\t' + ('a' if down else 'none') + '\tnone')
                for frame in range(3):
                    ra.run(1)
                    after = ra.read(pilot.address, 3)
                    require(after[:2], b'\x5a\x5a', f'{mode} mailbox and CPU copy')
                    counts.update(verify_frame(mode, log.readlines(), instances, before,
                                               down << 8, frame == 0))
                    deltas.append((after[2] - before) % 256)
                    before = after[2]
        return dict(counts), deltas


def tracer():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'wrapper.dylib'
        build(path)
        return path.read_bytes()


def check(app, core, pilot, wrapper):
    counts, baseline = measure(app, wrapper, core, pilot, 'baseline')
    require(baseline, [1] * 6, 'retained interrupt counter deltas')
    result = {'baseline': counts}
    for mode in ('single', 'secondary', 'preemptive'):
        result[mode], deltas = measure(app, wrapper, core, pilot, mode)
        require(deltas, baseline, f'{mode} vs baseline interrupt counter deltas')
    return result
