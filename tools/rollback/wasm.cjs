// SPDX-License-Identifier: MIT
// Same stdin checkpoint -> stdout trace interface as the native binary.
const fs = require('node:fs');
const [, , path, core] = process.argv;
if (!['gb', 'nes'].includes(core)) throw new Error('expected gb or nes');
const moduleBytes = fs.readFileSync(path);
const peer = new WebAssembly.Instance(new WebAssembly.Module(moduleBytes)).exports;
const input = fs.readFileSync(0);
const offset = peer.rollback_input(input.length);
new Uint8Array(peer.memory.buffer, offset, input.length).set(input);
const length = peer.rollback_run(Number(core === 'gb'));
process.stdout.write(new Uint8Array(peer.memory.buffer, peer.rollback_output(), length));
