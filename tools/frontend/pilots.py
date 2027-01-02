"""Original mailbox and interrupt-counter diagnostics for the GB and NES exports."""

from dataclasses import dataclass


def cartridge(ext):
    if ext == 'nes':
        rom = bytearray(16400)
        rom[:5] = b'NES\x1a\x01'
        # Clear $13, enable NMI, copy $811 (mirror of $11) to $12 forever.
        code = bytes.fromhex('78 a2 ff 9a a9 00 85 13 a9 80 8d 00 20 ad 11 08 85 12 4c 0d 80')
        rom[16:16 + len(code)] = code
        rom[48:51] = bytes.fromhex('e6 13 40')  # NMI: increment $13; RTI
        rom[-6:] = bytes.fromhex('20 80 00 80 20 80')
    else:
        rom = bytearray(32768)
        rom[0x143] = 0xc0 if ext == 'gbc' else 0
        # VBlank: increment $C103 without perturbing the copy in progress.
        handler = bytes.fromhex('f5 fa 03 c1 3c ea 03 c1 f1 d9')
        rom[64:64 + len(handler)] = handler
        # Clear counter, enable VBlank, copy echo $E101 to $C102 forever.
        code = bytes.fromhex('f3 31 fe ff af ea 03 c1 e0 0f 3e 01 ea ff ff fb fa 01 e1 ea 02 c1 18 f8')
        rom[256:256 + len(code)] = code
        rom[0x14d] = (-sum(rom[0x134:0x14d]) - 25) & 255
    return bytes(rom)


@dataclass(frozen=True)
class Pilot:
    ext: str
    address: int
    mirror: int
    video: int
    code: str
    # start, size, select, disconnect, type, address space; after preprocessing
    regions: tuple

    def content(self):
        return self.ext, cartridge(self.ext)

    @property
    def name(self):
        return 'Retroflux NES' if self.ext == 'nes' else 'Retroflux GB'

    def cheat(self, native):
        # RetroArch 26292d0e9 cheat_manager.c: handler 0 is a code string;
        # handler 1 indexes the concatenated SYSTEM_RAM chips, not CPU addresses.
        fields = {'cheats': 1, 'cheat0_enable': 'true', 'cheat0_handler': 0 if native else 1,
                  'cheat0_desc': 'Mailbox'}
        if native:
            fields['cheat0_code'] = self.code
        else:
            fields.update(cheat0_memory_search_size=3, cheat0_cheat_type=1,
                          cheat0_repeat_count=1, cheat0_address=self.address & 0xfff,
                          cheat0_value=0x5a)
        return ''.join(f'{k} = "{v}"\n' for k, v in fields.items())


PILOTS = {
    'nes': Pilot('nes', 0x11, 0x811, 0x10000, '0011:5A', (
        (0, 0x800, 0x1e000, 0x1800, 'system', ''),
        (0x10000, 0x800, 0x1f800, 0, 'video', 'CIRAM'))),
    'gb': Pilot('gb', 0xc101, 0xe101, 0x8000, '015A01C1', (
        (0xc000, 0x2000, 0xe000, 0, 'system', ''),
        (0x8000, 0x2000, 0xe000, 0, 'video', ''),
        (0xe000, 0x1000, 0xf000, 0, 'other', ''),
        (0xf000, 0x800, 0xf800, 0, 'other', ''),
        (0xf800, 0x400, 0xfc00, 0, 'other', ''),
        (0xfc00, 0x200, 0xfe00, 0, 'other', ''))),
    'gbc': Pilot('gbc', 0xc101, 0xe101, 0x48000, '015A01C1', (
        (0x40000, 0x8000, 0x78000, 0, 'system', 'WRAM'),
        (0x48000, 0x4000, 0x7c000, 0, 'video', 'VRAM'),
        (0xe000, 0x1000, 0x7f000, 0, 'other', ''),
        (0xc000, 0x1000, 0x7f000, 0, 'other', ''))),
}
