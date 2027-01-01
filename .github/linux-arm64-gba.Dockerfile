ARG BASE
FROM ${BASE}
# The distro's AArch64 clang omits the 32-bit ARM backend. Use Zig's
# self-contained Clang driver for the BIOS and conformance ROM assembly.
ADD --checksum=sha256:958ed7d1e00d0ea76590d27666efbf7a932281b3d7ba0c6b01b0ff26498f667f https://ziglang.org/download/0.15.2/zig-aarch64-linux-0.15.2.tar.xz /tmp/zig.tar.xz
RUN tar -xJf /tmp/zig.tar.xz -C /usr/local/bin --strip-components=1 zig-aarch64-linux-0.15.2/zig && \
    printf '%s\n' '#!/bin/sh' 'exec /usr/local/bin/zig clang "$@"' > /usr/local/bin/clang && \
    chmod +x /usr/local/bin/clang && \
    echo 'mov r0, r1' | clang --target=arm-none-eabi -march=armv4t -x assembler -c -o /dev/null -
