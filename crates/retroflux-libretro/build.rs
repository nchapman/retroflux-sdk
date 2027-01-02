fn main() {
    // The Android player enables gpu for its own UI, but imports core
    // frames through Vulkan readback, not a desktop display bridge.
    let os = std::env::var("CARGO_CFG_TARGET_OS").unwrap();
    let desktop = matches!(os.as_str(), "linux" | "macos");
    for (name, enabled) in [
        ("gl_host", desktop),
        ("vulkan_host", desktop || os == "android"),
        (
            "gpu_output",
            desktop && std::env::var_os("CARGO_FEATURE_GPU").is_some(),
        ),
    ] {
        println!("cargo::rustc-check-cfg=cfg({name})");
        if enabled {
            println!("cargo::rustc-cfg={name}");
        }
    }

    let headers = "../retroflux-libretro-sys";
    println!("cargo::rerun-if-changed={headers}/libretro.h");
    println!("cargo::rerun-if-changed=src/loader/log.c");
    cc::Build::new()
        .std("c11")
        .include(headers)
        .file("src/loader/log.c")
        .compile("retroflux_log");
}
