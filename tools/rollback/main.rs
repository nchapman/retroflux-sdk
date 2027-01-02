// SPDX-License-Identifier: MIT
use std::io::{self, Read, Write};

fn main() -> io::Result<()> {
    let gb = match std::env::args().nth(1).as_deref() {
        Some("gb") => true,
        Some("nes") => false,
        _ => panic!("expected gb or nes"),
    };
    let mut checkpoint = Vec::new();
    io::stdin().read_to_end(&mut checkpoint)?;
    io::stdout().write_all(&peer::run(gb, &checkpoint))
}
