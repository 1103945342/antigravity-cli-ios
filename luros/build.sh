#!/bin/sh
set -eu
: "${LUROS_PACKAGE_DIR:?run this through luros_project_build}"
: "${LUROS_PROJECT_ROOT:?}" "${LUROS_BOOTSTRAP:?}" "${LUROS_ARCHITECTURE:?}"
: "${LUROS_BUILD_ID:?}" "${TMPDIR:?}"
: "${LUROS_PREFIX?}"

version="${AGY_VERSION:-1.5.30}"
revision="${AGY_PACKAGE_REVISION:-4}"
sha256="${AGY_SHA256:-c211043dbfdc7883dd93be668cddb0677fb95ddfeaeb5a14a732016c8755bb5e}"
url="${AGY_URL:-https://github.com/google-antigravity/antigravity-cli/releases/download/1.5.30/agy_cli_mac_arm64.tar.gz}"
case "$version" in [0-9]*.[0-9]*.[0-9]*) ;; *) echo "invalid version: $version" >&2; exit 1 ;; esac
case "$revision" in ''|*[!0-9.]*) echo "invalid package revision: $revision" >&2; exit 1 ;; esac
case "$sha256" in ''|*[!0-9a-f]*) echo "invalid SHA-256: $sha256" >&2; exit 1 ;; esac
[ "${#sha256}" -eq 64 ] || { echo "invalid SHA-256 length" >&2; exit 1; }
stage="$(mktemp -d "${TMPDIR:?}agy-package.XXXXXX")"
work="$(mktemp -d "${TMPDIR:?}agy-work.XXXXXX")"
trap 'rm -rf -- "${stage:?}" "${work:?}"' EXIT

archive="${work:?}/agy_cli_mac_arm64.tar.gz"
curl -fL --retry 2 "$url" -o "$archive"
if command -v sha256sum >/dev/null 2>&1; then
    actual="$(sha256sum "$archive" | cut -d' ' -f1)"
else
    actual="$(shasum -a 256 "$archive" | cut -d' ' -f1)"
fi
[ -n "$actual" ] && [ "$actual" = "$sha256" ] || { echo "SHA-256 mismatch: $actual" >&2; exit 1; }
tar -xzf "$archive" -C "$work" antigravity
binary="${work:?}/antigravity"

python3 - "$binary" <<'PY'
import struct, sys
p = sys.argv[1]
replacements = {
    b'/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation': b'/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation',
    b'/System/Library/Frameworks/Security.framework/Versions/A/Security': b'/System/Library/Frameworks/Security.framework/Security',
    b'/System/Library/Frameworks/AVFoundation.framework/Versions/A/AVFoundation': b'/System/Library/Frameworks/AVFoundation.framework/AVFoundation',
    b'/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation': b'/System/Library/Frameworks/Foundation.framework/Foundation',
    b'/System/Library/Frameworks/AudioToolbox.framework/Versions/A/AudioToolbox': b'/System/Library/Frameworks/AudioToolbox.framework/AudioToolbox',
    b'/System/Library/Frameworks/CoreAudio.framework/Versions/A/CoreAudio': b'/System/Library/Frameworks/CoreAudio.framework/CoreAudio',
    b'/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit': b'/System/Library/Frameworks/IOKit.framework/IOKit',
    b'/System/Library/Frameworks/CoreServices.framework/Versions/A/CoreServices': b'/System/Library/Frameworks/CoreServices.framework/CoreServices',
}
dylib_commands = {0x0c, 0x18, 0x1f, 0x20, 0x23, 0x80000018, 0x8000001f, 0x80000023}
with open(p, 'r+b') as f:
    hdr = f.read(32)
    magic, cpu = struct.unpack_from('<Ii', hdr)
    if magic != 0xfeedfacf or cpu != 0x0100000c:
        raise SystemExit('expected a thin arm64 Mach-O')
    ncmds = struct.unpack_from('<I', hdr, 16)[0]
    off = 32
    found_platform = False
    for _ in range(ncmds):
        f.seek(off)
        raw = f.read(8)
        cmd, size = struct.unpack('<II', raw)
        if size < 8:
            raise SystemExit('invalid Mach-O load command')
        if cmd == 0x32:
            f.seek(off + 8)
            f.write(struct.pack('<I', 2))
            found_platform = True
        elif cmd in dylib_commands:
            f.seek(off + 8)
            name_offset = struct.unpack('<I', f.read(4))[0]
            if name_offset < size:
                f.seek(off + name_offset)
                raw_name = f.read(size - name_offset)
                old = raw_name.split(b'\0', 1)[0]
                new = replacements.get(old)
                if new is not None:
                    if len(new) >= len(old):
                        raise SystemExit('replacement install name does not fit')
                    f.seek(off + name_offset)
                    f.write(new + b'\0' * (size - name_offset - len(new)))
        off += size
    if not found_platform:
        raise SystemExit('LC_BUILD_VERSION not found')
    f.flush()
PY

python3 luros/patch_executable_path.py "$binary"
ldid -S"$LUROS_PROJECT_ROOT/Packaging/Tool.entitlements" "$binary"
usr="${stage:?}${LUROS_PREFIX}/usr"
mkdir -p "${usr:?}/bin" "${usr:?}/libexec/antigravity" "${stage:?}/DEBIAN"
cp "${binary:?}" "${usr:?}/libexec/antigravity/agy"
chmod 0755 "${usr:?}/libexec/antigravity/agy"
launcher="${usr:?}/bin/agy"
case "$LUROS_BOOTSTRAP" in
    roothide)
        clang -target arm64e-apple-ios16.0 -Wall -Wextra -Werror -Os luros/agy_launcher.c -o "$launcher"
        ;;
    rootless)
        slices="${work:?}/launcher-slices"
        mkdir -p "${slices:?}"
        clang -target arm64-apple-ios16.0 -Wall -Wextra -Werror -Os luros/agy_launcher.c -o "${slices:?}/arm64"
        clang -target arm64e-apple-ios16.0 -Wall -Wextra -Werror -Os luros/agy_launcher.c -o "${slices:?}/arm64e"
        lipo -create "${slices:?}/arm64" "${slices:?}/arm64e" -output "$launcher"
        ;;
    *) echo "unsupported bootstrap: $LUROS_BOOTSTRAP" >&2; exit 1 ;;
esac
ldid -S"$LUROS_PROJECT_ROOT/Packaging/Tool.entitlements" "$launcher"
if [ "${AGY_SKIP_NATIVE_VERSION_CHECK:-0}" != 1 ]; then
    PATH=/usr/bin:/bin "$launcher" --version
fi
cat > "${stage:?}/DEBIAN/control" <<EOF
Package: local.luros.antigravity.cli
Name: Antigravity CLI (iOS)
Version: ${version}-${revision}
Architecture: ${LUROS_ARCHITECTURE}
Author: Google Antigravity
Maintainer: Google Antigravity
Section: Development
Priority: optional
Homepage: https://antigravity.google/product/antigravity-cli
Icon: https://raw.githubusercontent.com/1103945342/antigravity-cli-ios/main/Packaging/icon.png
Description: Antigravity CLI adapted to run on jailbroken iOS.
EOF
dpkg-deb -b --root-owner-group "$stage" "${LUROS_PACKAGE_DIR:?}/"
