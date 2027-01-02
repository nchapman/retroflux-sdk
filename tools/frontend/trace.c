// SPDX-License-Identifier: MIT
/* Forward the SDK ABI unchanged, tracing only execution and temporary states. */
#include "libretro.h"
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void *core;
static FILE *trace;
static size_t offset;
static retro_environment_t environment;
static retro_input_state_t input;
static int mask, context;

static void fail(const char *reason) {
   fprintf(stderr, "latency tracer: %s\n", reason);
   _Exit(EXIT_FAILURE);
}

__attribute__((constructor)) static void open_core(void) {
   /* RetroArch copies the wrapper to a different path for its shadow core.
    * Each image needs its own Rust singleton, not another handle to one file. */
   Dl_info image;
   if (!dladdr(open_core, &image))
      fail("cannot identify wrapper image");
   bool primary = !strcmp(image.dli_fname, getenv("TRACE_WRAPPER"));
   core = dlopen(getenv(primary ? "TRACE_PRIMARY" : "TRACE_SECONDARY"),
                 RTLD_NOW | RTLD_LOCAL | RTLD_FIRST);
   if (!core)
      fail(dlerror());
   trace = fopen(getenv("TRACE_LOG"), "a");
   offset = strtoul(getenv("TRACE_OFFSET"), NULL, 10);
   if (!trace)
      fail("cannot open event log");
}

__attribute__((destructor)) static void close_core(void) {
   fclose(trace);
   dlclose(core);
}

static void *symbol(const char *name) {
   void *fn = dlsym(core, name);
   if (!fn)
      fail(dlerror());
   return fn;
}

#define REAL(name) ((__typeof__(&retro_##name))symbol("retro_" #name))
#define FORWARD(type, name, args, call) \
   type retro_##name args { return REAL(name) call; }

FORWARD(void, init, (void), ())
FORWARD(void, deinit, (void), ())
FORWARD(unsigned, api_version, (void), ())
FORWARD(void, get_system_info, (struct retro_system_info *p), (p))
FORWARD(void, get_system_av_info, (struct retro_system_av_info *p), (p))
FORWARD(void, set_video_refresh, (retro_video_refresh_t cb), (cb))
FORWARD(void, set_audio_sample, (retro_audio_sample_t cb), (cb))
FORWARD(void, set_audio_sample_batch, (retro_audio_sample_batch_t cb), (cb))
FORWARD(void, set_input_poll, (retro_input_poll_t cb), (cb))
FORWARD(void, set_controller_port_device, (unsigned p, unsigned d), (p, d))
FORWARD(void, reset, (void), ())
FORWARD(size_t, serialize_size, (void), ())
FORWARD(void, cheat_reset, (void), ())
FORWARD(void, cheat_set, (unsigned i, bool e, const char *c), (i, e, c))
FORWARD(bool, load_game, (const struct retro_game_info *g), (g))
FORWARD(bool, load_game_special, (unsigned t, const struct retro_game_info *g, size_t n), (t, g, n))
FORWARD(void, unload_game, (void), ())
FORWARD(unsigned, get_region, (void), ())
FORWARD(void *, get_memory_data, (unsigned id), (id))
FORWARD(size_t, get_memory_size, (unsigned id), (id))

static bool observe_environment(unsigned cmd, void *data) {
   bool ok = environment(cmd, data);
   if (cmd == RETRO_ENVIRONMENT_GET_SAVESTATE_CONTEXT && ok && data)
      context = *(int *)data;
   return ok;
}

void retro_set_environment(retro_environment_t cb) {
   environment = cb;
   REAL(set_environment)(cb ? observe_environment : NULL);
}

static int16_t observe_input(unsigned port, unsigned device, unsigned index, unsigned id) {
   int16_t value = input(port, device, index, id);
   if (!port && device == RETRO_DEVICE_JOYPAD && !index && id == RETRO_DEVICE_ID_JOYPAD_MASK) {
      if (mask != -1 && mask != (uint16_t)value)
         fail("conflicting joypad masks within a frame");
      mask = (uint16_t)value;
   }
   return value;
}

void retro_set_input_state(retro_input_state_t cb) {
   input = cb;
   REAL(set_input_state)(cb ? observe_input : NULL);
}

static unsigned char *counter(void) {
   unsigned char *ram = retro_get_memory_data(RETRO_MEMORY_SYSTEM_RAM);
   if (!ram || offset >= retro_get_memory_size(RETRO_MEMORY_SYSTEM_RAM))
      fail("interrupt counter outside system RAM");
   return ram + offset;
}

static void record(const char *action, int before, int detail) {
   unsigned char *p = counter();
   fprintf(trace, "%p %p %s %d %d %d\n", (void *)REAL(run), (void *)p, action, before, *p, detail);
   if (fflush(trace) || ferror(trace))
      fail("cannot write event log");
}

void retro_run(void) {
   int before = *counter();
   enum retro_execution_phase phase = RETRO_EXECUTION_PHASE_UNKNOWN;
   bool ok = environment(RETRO_ENVIRONMENT_GET_EXECUTION_PHASE, &phase);
   mask = -1;
   REAL(run)();
   const char *action = !ok ? "unsupported" :
      phase == RETRO_EXECUTION_PHASE_RETAINED ? "retained" :
      phase == RETRO_EXECUTION_PHASE_REPLAY ? "replay" :
      phase == RETRO_EXECUTION_PHASE_SPECULATIVE ? "speculative" : "unknown";
   record(action, before, mask);
}

bool retro_serialize(void *data, size_t size) {
   int before = *counter();
   context = -1;
   bool ok = REAL(serialize)(data, size);
   record(ok ? "save" : "save_failed", before, context);
   return ok;
}

bool retro_unserialize(const void *data, size_t size) {
   int before = *counter();
   context = -1;
   bool ok = REAL(unserialize)(data, size);
   record(ok ? "restore" : "restore_failed", before, context);
   return ok;
}
