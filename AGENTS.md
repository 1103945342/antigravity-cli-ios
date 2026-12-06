# Antigravity CLI workspace

This workspace packages the official Antigravity CLI macOS arm64 release for jailbroken iOS. The upstream repository contains documentation/examples, not the CLI implementation source.

## Build and install

- `luros_project_build` runs `luros/build.sh`; it downloads the pinned 1.5.25 macOS arm64 archive, verifies the fixed SHA-256, extracts the `antigravity` Mach-O, retargets `LC_BUILD_VERSION` to iOS, rewrites the known macOS Frameworks `Versions/*` install names to iOS framework paths, signs with `ldid -S`, verifies `--version`, and packages the command as `/usr/bin/agy`.
- Run `luros_package_install` only with the artifact and digest returned by the build tool. Do not install with dpkg or run the upstream installer.
- To run: `agy --version`, `agy --help`, then `agy` for interactive mode. The upstream `agy install` command was not run because it writes shell configuration.

## Adaptation notes

- The device `vtool` crashed while rewriting this 250 MB Go Mach-O, so `luros/build.sh` patches the fixed-size Mach-O load commands using Python's standard library.
- Starting with package `1.5.25-3`, `luros/patch_executable_path.py` adjusts the pinned Go startup code before signing. When its Apple-vector executable path is empty, it obtains the path from `_NSGetExecutablePath` instead. The archive digest and original instruction bytes guard the version-specific patch.
- Starting with package `1.5.25-4`, `/usr/bin/agy` is a native launcher. It resolves its installed bin directory on each launch, prepends that directory to the CLI process's `PATH`, and execs the patched CLI from `../libexec/antigravity/agy`. No shell profile or global `PATH` changes are needed.
- Device checks: `agy --version` for startup; in a newly started iGhostVT session, type just `agy` and ask it to execute `echo ok` and `pwd` to verify the command runner. An older process must be exited before testing an upgrade.
- Non-interactive use: `agy --print='prompt'` (the prompt must be glued to the flag with `=`, other flags before it), model slugs with the effort baked in from `agy models`, e.g. `--model gemini-4-hydrogen-low`. The `antigravity-cli` skill holds the details.
- The package identifier is currently `local.luros.antigravity.cli`, as chosen for the first install. Do not change it after installation without agreeing a package migration.
