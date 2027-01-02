"""Check what the guest observed, not just whether a command was acknowledged."""

import re

from .session import launch


def require(actual, expected, label):
    if actual != expected:
        raise RuntimeError(f'{label}: expected {expected!r}, got {actual!r}')


def warmup(ra, pilot):
    ra.run(5)
    ra.expect('GET_STATUS', f'GET_STATUS PAUSED {re.escape(pilot.name)},probe')


def memory_map(ra, pilot):
    ra.send('GET_MEMORY_MAP')
    ra.send('GET_STATUS')  # Delimit the multiline map even if a descriptor is missing.
    for start, size, select, disconnect, kind, space in pilot.regions:
        row = f'{start:x}\t{size:x}\t{select:x}\t{disconnect:x}\t{kind}\trw\tlittle\t{space}'
        ra.reply(re.escape(row))
    ra.reply(f'GET_STATUS PAUSED {re.escape(pilot.name)},probe')


def mailbox(ra, pilot, write, expected):
    ra.write(pilot.address, write)
    ra.run(3)  # Allow a post-frame write and a subsequent guest copy.
    pair = bytes([expected, expected])
    require(ra.read(pilot.address, 2), pair, 'mailbox and CPU copy')
    require(ra.read(pilot.mirror, 2), pair, 'CPU mirror')


def advance(ra, pilot, frames):
    before = ra.read(pilot.address, 3)
    ra.run(frames)
    after = ra.read(pilot.address, 3)
    require((after[2] - before[2]) % 256, frames, 'interrupt counter delta')
    return before, after


def states(app, core, pilot):
    with launch(app, core, pilot.content()) as ra:
        warmup(ra, pilot)
        memory_map(ra, pilot)
        ra.write(pilot.video, 0x37)
        mailbox(ra, pilot, 0x5a, 0x5a)
        require(ra.read(pilot.video, 1), b'\x37', 'video RAM')
        ra.slot('SAVE')
        before, after = advance(ra, pilot, 30)
        ra.write(pilot.video, 0x49)
        mailbox(ra, pilot, 0xa5, 0xa5)
        require(ra.read(pilot.video, 1), b'\x49', 'edited video RAM')
        ra.slot('LOAD')
        require(ra.read(pilot.video, 1), b'\x37', 'restored video RAM')
        require(advance(ra, pilot, 30), (before, after), 'restore and replay')
        mailbox(ra, pilot, 0x42, 0x42)
    return {'map_rows': len(pilot.regions), 'replay_frames': 30}


def rewind(app, core, pilot):
    with launch(app, core, pilot.content(), settings={'rewind_enable': True}) as ra:
        warmup(ra, pilot)
        ra.run(120)
        before, after = advance(ra, pilot, 60)
        ra.expect('REWIND_SECONDS 1', r'REWIND_SECONDS 1\.0 seconds, 60 frames', bare=True)
        require(advance(ra, pilot, 60), (before, after), 'rewind and replay')
    return {'rewound': 60, 'replay_counter': after[2]}


def cheats(app, core, pilot, native):
    def install(home, env):
        directory = home / 'cheat_database_path' / pilot.name
        directory.mkdir()
        (directory / 'probe.cht').write_text(pilot.cheat(native))

    with launch(app, core, pilot.content(), settings={'apply_cheats_after_load': True},
                prepare=install) as ra:
        warmup(ra, pilot)
        mailbox(ra, pilot, 0xa5, 0x5a)
        # CHEAT_TOGGLE is a hotkey, not a request with a reply. Frame steps
        # let RetroArch apply the edge and release it before the next one.
        ra.send('CHEAT_TOGGLE')
        ra.run(2)
        mailbox(ra, pilot, 0x42, 0x42)
        ra.send('CHEAT_TOGGLE')
        ra.run(2)
        mailbox(ra, pilot, 0x24, 0x5a)
    return {'handler': 'core' if native else 'frontend', 'toggle': 'on/off/on'}
