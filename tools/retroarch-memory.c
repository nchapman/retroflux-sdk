// SPDX-License-Identifier: MIT
// Link one trusted SDK export with RetroArch's actual descriptor helpers.
// See docs/retroarch-pilots.md. This is not the RetroArch runloop.
#include <memory/memdesc.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(expr) do { if (!(expr)) { \
   fprintf(stderr, "line %d: %s\n", __LINE__, #expr); exit(1); \
} } while (0)

static struct retro_memory_descriptor descriptors[16];
static unsigned count;

static bool environment(unsigned cmd, void *data) {
   if (cmd == RETRO_ENVIRONMENT_SET_MEMORY_MAPS) {
      const struct retro_memory_map *map = data;
      CHECK(map && map->descriptors && map->num_descriptors > 0);
      CHECK(map->num_descriptors <= sizeof(descriptors) / sizeof(*descriptors));
      count = map->num_descriptors;
      // SDK export keeps the names and backing allocations alive to unload.
      memcpy(descriptors, map->descriptors, count * sizeof(*descriptors));
      CHECK(memdesc_preprocess(descriptors, count));
      return true;
   }
   return cmd == RETRO_ENVIRONMENT_SET_PIXEL_FORMAT;
}

static void video(const void *data, unsigned w, unsigned h, size_t pitch) {
   (void)data; (void)w; (void)h; (void)pitch;
}
static size_t audio(const int16_t *data, size_t frames) { (void)data; return frames; }
static void poll(void) {}
static int16_t input(unsigned port, unsigned device, unsigned index, unsigned id) {
   (void)port; (void)device; (void)index; (void)id; return 0;
}

// Mailbox copied by the CPU through its mirror, not by the host.
static struct retro_game_info cartridge(bool nes, bool color) {
   static uint8_t rom[32768];
   if (nes) {
      const uint8_t code[] = {0xad,0x11,0x08, 0x85,0x12, 0x4c,0,0x80};
      memcpy(rom, "NES\x1a\x01", 5);
      memcpy(rom + 16, code, sizeof(code));
      rom[16 + 0x3ffd] = 0x80;
      return (struct retro_game_info){"mailbox.nes", rom, 16 + 16384, NULL};
   }
   const uint8_t code[] = {0xfa,1,0xe1, 0xea,2,0xc1, 0x18,0xf8};
   memcpy(rom + 0x100, code, sizeof(code));
   rom[0x143] = color ? 0xc0 : 0;
   for (unsigned i = 0x134; i <= 0x14c; ++i)
      rom[0x14d] -= rom[i] + 1;
   return (struct retro_game_info){color ? "mailbox.gbc" : "mailbox.gb", rom, sizeof(rom), NULL};
}

static void span(unsigned start, size_t len, const void *base, size_t first) {
   for (size_t i = 0; i < len; ++i) {
      size_t offset = 0;
      const struct retro_memory_descriptor *d = memdesc_find(descriptors, count, start + i, &offset);
      CHECK(d && d->ptr == base && d->offset + offset == first + i);
   }
}

static void chip(unsigned flag, const void *base, size_t len, const char *space) {
   unsigned matches = 0;
   for (unsigned i = 0; i < count; ++i) {
      const struct retro_memory_descriptor *d = &descriptors[i];
      if (!(d->flags & flag)) continue;
      CHECK(d->ptr == base && !d->offset && d->len == len && !(d->flags & RETRO_MEMDESC_CONST));
      CHECK(!strcmp(d->addrspace ? d->addrspace : "", space));
      ++matches;
   }
   CHECK(matches == 1);
}

int main(int argc, char **argv) {
   CHECK(argc == 2);
   bool nes = !strcmp(argv[1], "nes"), color = !strcmp(argv[1], "cgb");
   CHECK(nes || color || !strcmp(argv[1], "dmg"));
   struct retro_game_info game = cartridge(nes, color);
   retro_set_environment(environment);
   retro_set_video_refresh(video);
   retro_set_audio_sample_batch(audio);
   retro_set_input_poll(poll);
   retro_set_input_state(input);
   retro_init();
   CHECK(retro_load_game(&game));
   CHECK(count);
   uint8_t *ram = retro_get_memory_data(RETRO_MEMORY_SYSTEM_RAM);
   uint8_t *vram = retro_get_memory_data(RETRO_MEMORY_VIDEO_RAM);
   CHECK(ram && vram && ram != vram);
   size_t system = nes ? 0x800 : color ? 0x8000 : 0x2000;
   size_t video_size = nes ? 0x800 : color ? 0x4000 : 0x2000;
   CHECK(retro_get_memory_size(RETRO_MEMORY_SYSTEM_RAM) == system);
   CHECK(retro_get_memory_size(RETRO_MEMORY_VIDEO_RAM) == video_size);
   chip(RETRO_MEMDESC_SYSTEM_RAM, ram, system, color ? "WRAM" : "");
   chip(RETRO_MEMDESC_VIDEO_RAM, vram, video_size, nes ? "CIRAM" : color ? "VRAM" : "");
   if (nes) {
      for (unsigned addr = 0; addr < 0x2000; addr += 0x800)
         span(addr, 0x800, ram, 0);
      span(0x10000, 0x800, vram, 0);
   } else {
      span(0xc000, color ? 0x1000 : 0x2000, ram, 0);
      span(0xe000, color ? 0x1000 : 0x1e00, ram, 0);
      if (!color) span(0x8000, 0x2000, vram, 0);
      size_t offset;
      CHECK(!memdesc_find(descriptors, count, 0xfe00, &offset));
      if (color) {
         CHECK(!memdesc_find(descriptors, count, 0xd000, &offset));
         CHECK(!memdesc_find(descriptors, count, 0x8000, &offset));
         span(0x40000, system, ram, 0);
         span(0x48000, video_size, vram, 0);
      }
   }
   unsigned mailbox = nes ? 0x11 : 0x101;
   for (unsigned value = 0x5a; value <= 0xa5; value += 0x4b) {
      ram[mailbox] = value;
      retro_run();
      CHECK(retro_get_memory_data(RETRO_MEMORY_SYSTEM_RAM) == ram);
      CHECK(retro_get_memory_data(RETRO_MEMORY_VIDEO_RAM) == vram);
      CHECK(ram[mailbox + 1] == value);
   }
   // Lab stops after rejected state transfers. Check recovery at the ABI
   // directly, including that the retained pointers still reach the CPU.
   size_t size = retro_serialize_size();
   CHECK(size > 1 && size <= 1024 * 1024);
   uint8_t *state = malloc(size);
   CHECK(state && retro_serialize(state, size));
   uint8_t saved_video = vram[video_size - 1];
   ram[mailbox] = 0x42;
   vram[video_size - 1] ^= 0xff;
   CHECK(!retro_unserialize(state, 1));
   CHECK(retro_get_memory_data(RETRO_MEMORY_SYSTEM_RAM) == ram);
   CHECK(retro_get_memory_data(RETRO_MEMORY_VIDEO_RAM) == vram);
   CHECK(ram[mailbox] == 0x42 && vram[video_size - 1] != saved_video);
   retro_run();
   CHECK(ram[mailbox + 1] == 0x42);
   retro_reset();
   CHECK(retro_get_memory_data(RETRO_MEMORY_SYSTEM_RAM) == ram);
   CHECK(retro_get_memory_data(RETRO_MEMORY_VIDEO_RAM) == vram);
   CHECK(retro_unserialize(state, size));
   free(state);
   CHECK(retro_get_memory_data(RETRO_MEMORY_SYSTEM_RAM) == ram);
   CHECK(retro_get_memory_data(RETRO_MEMORY_VIDEO_RAM) == vram);
   CHECK(ram[mailbox] == 0xa5 && vram[video_size - 1] == saved_video);
   retro_unload_game();
   retro_deinit();
   printf("PASS %s: %u descriptors, aliases and CPU mailbox\n", argv[1], count);
   return 0;
}
