"""Opt-in loopback rollback check. Never host with a stock RetroArch executable."""

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from . import latency, session
from .checks import require
from .pilots import PILOTS

# Audited arm64 diagnostic build of 26292d0e9. The stock server binds wildcard
# sockets, even with announcements off. A sandbox port rule alone is not enough.
DIAGNOSTIC = 'a93c7af213027f803c5fd5e0056c0018c1c4f11d35296fb09365087070866676'


def controller_rom(pilot):
    rom = bytearray(pilot.content()[1])
    if pilot.ext == 'nes':
        # Latch the two controllers, read A into $14 and $15; relocate NMI.
        code = bytes.fromhex('78 a2 ff 9a a9 00 85 13 a9 80 8d 00 20 '
                             'a9 01 8d 16 40 a9 00 8d 16 40 ad 16 40 29 01 85 14 '
                             'ad 17 40 29 01 85 15 4c 0d 80')
        rom[16:16 + len(code)] = code
        rom[80:83] = bytes.fromhex('e6 13 40')
        rom[-6:] = bytes.fromhex('40 80 00 80 40 80')
    else:
        # Keep the VBlank counter and sample active-low A and B into $C104.
        code = bytes.fromhex('3e 10 e0 00 f0 00 2f e6 03 ea 04 c1 18 f6')
        rom[272:272 + len(code)] = code
    return bytes(rom)


def evidence(host, client):
    """Correlate transmitted, received and actually compared CRCs, not just clean logs."""
    def events(log, kind):
        return [(int(f), int(v, 16)) for f, v in re.findall(
            rf'^\[RFX\] {kind} frame=(\d+) value=([0-9A-F]{{8}})$', log, re.M)]

    corrections = []
    replayed = 0
    for log, forced in ((host, 0), (client, 1)):
        summaries = re.findall(r'^\[RFX\] corrections=(\d+) restores=(\d+) forced=(\d+) '
                               r'failures=(\d+) replayed=(\d+) dropped=(\d+)$', log, re.M)
        require(len(summaries), 1, 'netplay teardown')
        count, loads, syncs, failures, runs, dropped = map(int, summaries[0])
        changes = events(log, 'CORRECTION')
        restores = events(log, 'FORCED_RESTORE')
        require((loads, syncs, failures, dropped), (count + forced, forced, 0, 0), 'state transfers')
        require((len(changes), len(restores)), (count, forced), 'restore events')
        if 'MISMATCH' in log or any(end <= start for start, end in changes):
            raise RuntimeError('checksum mismatch or empty correction')
        require(runs, sum(end - start for start, end in changes + restores), 'replayed frames')
        replayed += sum(end - start for start, end in changes)
        corrections.extend(changes)
    if not corrections or not replayed:
        raise RuntimeError('no predicted input was corrected')
    local = set(events(host, 'LOCAL'))
    received = set(events(client, 'RECEIVED'))
    matches = set(events(client, 'MATCH'))
    last = max(end for _, end in corrections)
    if not matches <= (local & received) or any(not crc for _, crc in matches):
        raise RuntimeError('missing or zero peer CRC')
    if len({frame for frame, _ in matches if frame > last}) < 3:
        raise RuntimeError('insufficient CRC checks after correction')
    return dict(corrections=len(corrections), corrected_frames=replayed, matched_checksums=len(matches))


def start(stack, home, port, server, diagnostic, wrapper, core, pilot, rom):
    home.mkdir()
    nes = pilot.ext == 'nes'
    binary = home / 'retroarch'
    shutil.copy(diagnostic, binary)
    require(hashlib.sha256(binary.read_bytes()).hexdigest(), DIAGNOSTIC, 'loopback-only build')
    (home / 'portable.txt').touch()
    library = home / 'pilot_libretro.dylib'
    shutil.copyfile(wrapper, library)
    real = home / 'real.dylib'
    real.write_bytes(core)
    content = home / f'probe.{pilot.ext}'
    content.write_bytes(rom)
    config = session.configure(home, dict(
        netplay_ip_port=port, netplay_lockstep=False, netplay_link=False,
        netplay_use_mitm_server=False, netplay_start_as_spectator=False,
        netplay_allow_slaves=False, netplay_require_slaves=False, netplay_allow_pausing=False,
        netplay_check_frames=5, netplay_input_latency_frames_min=0, netplay_input_latency_frames_range=0,
        netplay_request_device_p1=server or not nes, netplay_request_device_p2=nes and not server,
        netplay_share_digital=0 if nes else 2))
    (home / 'options.cfg').write_text('retroflux_gb_rtc = "Emulated"\nretroflux_gb_mix_frames = "Disabled"\n')
    # A FIFO gives the controller a frame clock without pausing either peer.
    fifo = home / 'events'
    os.mkfifo(fifo)
    fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
    stack.callback(os.close, fd)
    env = session.environment(home)
    env.update(TRACE_LOG=str(fifo), TRACE_OFFSET=str((pilot.address & 0xfff) + 2),
               TRACE_WRAPPER=str(library), TRACE_PRIMARY=str(real), TRACE_SECONDARY=str(real))
    policy = f'''(deny network*)
        (allow network-bind (local tcp "localhost:{port}"))
        (allow network-inbound (local tcp "localhost:{port}"))
        (allow network-outbound (remote tcp "localhost:{port}"))'''
    role = ['-H'] if server else ['-C', '127.0.0.1']
    args = [binary, '-v', '--log-file', home / 'log', '-c', config, '-L', library, *role,
            f'--port={port}', f'--nick={home.name}', '--check-frames=5', '--max-frames=600', content]
    log = stack.enter_context((home / 'stderr').open('wb'))
    process = stack.enter_context(subprocess.Popen(session.sandbox(home, policy) + args,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=log, cwd=home, env=env))
    stack.callback(process.kill)
    peer = session.Frontend(process, home)
    peer.expect('VERSION', r'[0-9.]+')
    return peer, fd


def exercise(host, client, pilot):
    peers = dict([host, client])
    pending = {fd: b'' for fd in peers.values()}
    deadline = time.monotonic() + 20
    frames = 0

    def advance(target):
        nonlocal frames
        while frames < target:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError('netplay stalled')
            ready, _, _ = select.select(list(pending), [], [], remaining)
            for fd in ready:
                lines = (pending[fd] + os.read(fd, 32768)).split(b'\n')
                pending[fd] = lines.pop()
                if len(pending[fd]) > 512 or any(b'_failed ' in line for line in lines):
                    raise RuntimeError('invalid state transfer trace')
                if fd == client[1]:
                    frames += sum(b' retained ' in line for line in lines)

    advance(45)
    nes = pilot.ext == 'nes'
    values = (b'\x01\x00', b'\x01\x01', b'\x00\x01', b'\x00\x00') if nes else (
        b'\x01', b'\x03', b'\x02', b'\x00')
    for i, expected in enumerate(values * 2):
        peer = client[0] if i % 2 else host[0]
        key = 'a' if nes or not i % 2 else 'b'
        # Both peers inject their own local pad 1. NES assigns the client to
        # port two; GB combines the two local devices on one shared port.
        peer.expect(f'SET_INPUT 1 {key} {int(i % 4 < 2)}', r'1\t.+\tnone')
        advance(frames + 20)
        for reader in peers:
            require(reader.read(pilot.address + 3, len(expected)), expected, 'guest joypads')
    advance(frames + 45)
    for peer in peers:
        peer.send('QUIT')
    for peer in peers:
        require(peer.process.wait(timeout=5), 0, 'netplay exit')
    return evidence(*[(peer.home / 'stderr').read_text() for peer in peers])


def check(diagnostic, core, pilot):
    rom = controller_rom(pilot)
    with tempfile.TemporaryDirectory(dir='/private/tmp') as tmp, ExitStack() as stack:
        root = Path(tmp)
        wrapper = root / 'wrapper.dylib'
        latency.build(wrapper)
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        args = diagnostic, wrapper, core, pilot, rom
        host = start(stack, root / 'host', port, True, *args)
        client = start(stack, root / 'client', port, False, *args)
        result = exercise(host, client, pilot)
        return dict(result, guest=pilot.ext, core_sha256=hashlib.sha256(core).hexdigest(),
                    frontend_sha256=DIAGNOSTIC, content_sha256=hashlib.sha256(rom).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--diagnostic', required=True, type=Path, help='audited loopback-only executable')
    parser.add_argument('--nes', type=Path, help='trusted NES release dylib')
    parser.add_argument('--gb', type=Path, help='trusted GB release dylib')
    args = parser.parse_args()
    if sys.platform != 'darwin' or not (args.nes or args.gb):
        parser.error('requires macOS and --gb and/or --nes')
    try:
        for guest, pilot in PILOTS.items():
            core = args.nes if guest == 'nes' else args.gb
            if core:
                print(json.dumps(check(args.diagnostic, core.read_bytes(), pilot)), flush=True)
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f'Loopback qualification failed: {exc}\n')


if __name__ == '__main__':
    main()
