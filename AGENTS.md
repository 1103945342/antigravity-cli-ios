# Antigravity CLI workspace

This workspace packages the official Antigravity CLI macOS arm64 release for jailbroken iOS. The upstream repository contains documentation/examples, not the CLI implementation source.

## Build and install

- `luros_project_build` runs `luros/build.sh`; it downloads the pinned 1.5.25 macOS arm64 archive, verifies the fixed SHA-256, extracts the `antigravity` Mach-O, retargets `LC_BUILD_VERSION` to iOS, rewrites the known macOS Frameworks `Versions/*` install names to iOS framework paths, signs with `ldid -S`, verifies `--version`, and packages the command as `/usr/bin/agy`.
- Run `luros_package_install` only with the artifact and digest returned by the build tool. Do not install with dpkg or run the upstream installer.
- To run: `agy --version`, `agy --help`, then `agy` for interactive mode. The upstream `agy install` command was not run because it writes shell configuration.

## Adaptation notes

- The device `vtool` crashed while rewriting this 250 MB Go Mach-O, so `luros/build.sh` patches the fixed-size Mach-O load commands using Python's standard library.
- Starting with package `1.5.25-3`, `luros/patch_executable_path.py` adjusts Go's `runtime.sysargs` before signing. The script now locates `runtime.sysargs`, the `_malloc`/`_free`/`_dlsym`/`_strlen` Mach-O stubs, the `executable_path=` padding and the `_NSGetExecutablePath` string from the downloaded binary's own metadata, and verifies the written bytes with `--verify`.
- Starting with package `1.5.25-4`, `/usr/bin/agy` is a native launcher. It resolves its installed bin directory on each launch, prepends that directory to the CLI process's `PATH`, and execs the patched CLI from `../libexec/antigravity/agy`. No shell profile or global `PATH` changes are needed.
- `.github/workflows/build-release.yml` resolves the latest upstream stable release every 6 hours, on every push to `main`, and on manual dispatch. It passes `AGY_VERSION`, `AGY_SHA256` and `AGY_URL` to `luros/build.sh`, builds both `roothide` (`iphoneos-arm64e`) and `rootless` (`iphoneos-arm64`) packages on GitHub's `macos-26` Apple Silicon runner, tests the launcher's PATH/argument forwarding, verifies Mach-O platforms, architectures, patch bytes, entitlements and package layout, then publishes the `.deb` files and `SHA256SUMS` to GitHub Releases. Scheduled runs skip when that upstream version already has a release; push/manual runs always build. CI uses `AGY_SKIP_NATIVE_VERSION_CHECK=1` because the iOS CLI cannot execute on macOS, and package versions are `<upstream>-4.<run_number>` so every build upgrades cleanly. `luros/build.sh` defaults to upstream `1.5.30` for local builds and accepts the same environment overrides.
- Device checks: `agy --version` for startup; in a newly started iGhostVT session, type just `agy` and ask it to execute `echo ok` and `pwd` to verify the command runner. An older process must be exited before testing an upgrade.
- Non-interactive use follows the `antigravity-cli` skill: `agy --print='prompt'`, no `--model`, the CLI's own model setting decides.
- The package identifier is currently `local.luros.antigravity.cli`, as chosen for the first install. Do not change it after installation without agreeing a package migration.
- Package metadata uses the official `Google Antigravity` author/maintainer, the official homepage, and the icon at `Packaging/icon.png` (served from the repository's raw URL). Package revision suffixes must contain only digits and dots so versions stay clean (for example `1.5.30-4.9`, never a `+hakimi` suffix). `CHANGELOG.md` mirrors upstream `google-antigravity/antigravity-cli`.
