#!/bin/sh
set -eu
: "${LUROS_PACKAGE_DIR:?run this through luros_project_build}"
: "${LUROS_PROJECT_ROOT:?}" "${LUROS_BOOTSTRAP:?}" "${LUROS_ARCHITECTURE:?}"
: "${LUROS_BUILD_ID:?}" "${TMPDIR:?}"
: "${LUROS_PREFIX?}"

version="${AGY_VERSION:-1.6.0}"
revision="${AGY_PACKAGE_REVISION:-4}"
sha256="${AGY_SHA256:-5830673a80a70354ac4138610536c99994973de7a2f7545a09ad975101bdeab0}"
url="${AGY_URL:-https://github.com/google-antigravity/antigravity-cli/releases/download/1.6.0/agy_cli_mac_arm64.tar.gz}"
case "$version" in [0-9]*.[0-9]*.[0-9]*) ;; *) echo "invalid version: $version" >&2; exit 1 ;; esac
case "$revision" in ''|*[!0-9.]*) echo "invalid package revision: $revision" >&2; exit 1 ;; esac
case "$sha256" in ''|*[!0-9a-f]*) echo "invalid SHA-256: $sha256" >&2; exit 1 ;; esac
[ "${#sha256}" -eq 64 ] || { echo "invalid SHA-256 length" >&2; exit 1; }
stage="$(mktemp -d "${TMPDIR:?}agy-package.XXXXXX")"
work="$(mktemp -d "${TMPDIR:?}agy-work.XXXXXX")"
smoke=""
cleanup() {
    rm -rf -- "${stage:?}" "${work:?}"
    if [ -n "$smoke" ]; then rm -rf -- "${smoke:?}"; fi
}
trap cleanup EXIT

archive="${work:?}/agy_cli_mac_arm64.tar.gz"
curl --http1.1 -fL --retry 5 --retry-all-errors -C - "$url" -o "$archive"
if command -v sha256sum >/dev/null 2>&1; then
    actual="$(sha256sum "$archive" | cut -d' ' -f1)"
else
    actual="$(shasum -a 256 "$archive" | cut -d' ' -f1)"
fi
[ -n "$actual" ] && [ "$actual" = "$sha256" ] || { echo "SHA-256 mismatch: $actual" >&2; exit 1; }
tar -xzf "$archive" -C "$work" antigravity
binary="${work:?}/antigravity"

python3 - "$binary" <<'PY'
import os, re, struct, sys
p = sys.argv[1]
weak_frameworks = {b'ApplicationServices'}
stub_policies = {
    b'_AXIsProcessTrusted': b'\x00\x00\x80\x52\xc0\x03\x5f\xd6\x1f\x20\x03\xd5',
    b'_CGPreflightScreenCaptureAccess': b'\x00\x00\x80\x52\xc0\x03\x5f\xd6\x1f\x20\x03\xd5',
    b'_CGRequestScreenCaptureAccess': b'\xc0\x03\x5f\xd6\x1f\x20\x03\xd5\x1f\x20\x03\xd5',
}
framework_re = re.compile(rb'^/System/Library/Frameworks/([^/]+)\.framework/')
dylib_commands = {0x0c, 0x18, 0x1f, 0x20, 0x23, 0x80000018, 0x8000001f, 0x80000023}
rewritten = set()
sections = {}
symtab = None
indirect = None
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
        if cmd == 0x19:
            f.seek(off + 64)
            nsects = struct.unpack('<I', f.read(4))[0]
            for i in range(nsects):
                s = off + 72 + i * 80
                f.seek(s)
                sectname = f.read(16).split(b'\0', 1)[0]
                seg = f.read(16).split(b'\0', 1)[0]
                addr, sz = struct.unpack('<QQ', f.read(16))
                soff, align, reloff, nreloc, flags, res1, res2, res3 = struct.unpack('<IIIIIIII', f.read(32))
                sections[(seg, sectname)] = {'offset': soff, 'size': sz, 'res1': res1, 'res2': res2}
        elif cmd == 0x2:
            f.seek(off + 8)
            symtab = struct.unpack('<IIII', f.read(16))
        elif cmd == 0xb:
            f.seek(off + 56)
            indirect = struct.unpack('<II', f.read(8))
        elif cmd == 0x32:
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
                new = None
                m = framework_re.match(old)
                if m is not None:
                    name = m.group(1)
                    if name in weak_frameworks:
                        new = b'/System/Library/Frameworks/' + name + b'.framework/' + name
                        f.seek(off)
                        f.write(struct.pack('<I', 0x80000018))
                    elif b'/Versions/' in old:
                        new = b'/System/Library/Frameworks/' + name + b'.framework/' + name
                        rewritten.add(name)
                if new is not None and new != old:
                    if len(new) >= len(old):
                        raise SystemExit(f'replacement install name does not fit: {old!r}')
                    f.seek(off + name_offset)
                    f.write(new + b'\0' * (size - name_offset - len(new)))
        off += size
    if not found_platform:
        raise SystemExit('LC_BUILD_VERSION not found')
    if not symtab or not indirect:
        raise SystemExit('missing Mach-O symbol tables')
    symoff, nsyms, stroff, strsize = symtab
    indoff, nindirect = indirect
    if (b'__TEXT', b'__stubs') in sections:
        stubs = sections[(b'__TEXT', b'__stubs')]
        stub_size = stubs['res2'] or 12
        count = stubs['size'] // stub_size
        patched_stubs = set()
        for i in range(count):
            f.seek(indoff + (stubs['res1'] + i) * 4)
            si = struct.unpack('<I', f.read(4))[0]
            if si & 0xc0000000 or si >= nsyms:
                continue
            f.seek(symoff + si * 16)
            strx = struct.unpack('<I', f.read(4))[0]
            if strx >= strsize:
                continue
            f.seek(stroff + strx)
            name = f.read(128).split(b'\0', 1)[0]
            policy = stub_policies.get(name)
            if policy is None:
                continue
            if stub_size < len(policy):
                raise SystemExit(f'stub too small for {name!r}')
            f.seek(stubs['offset'] + i * stub_size)
            f.write(policy)
            f.write(b'\x1f\x20\x03\xd5' * (stub_size - len(policy)))
            patched_stubs.add(name.decode())
        if patched_stubs:
            print('patched macOS-only import stubs: ' + ', '.join(sorted(patched_stubs)))
    f.flush()
sdkroot = os.environ.get('SDKROOT')
if not sdkroot:
    raise SystemExit('SDKROOT is required to validate iOS framework dependencies')
missing = sorted(name.decode() for name in rewritten
                 if not os.path.isdir(os.path.join(sdkroot, 'System', 'Library', 'Frameworks', name.decode() + '.framework')))
if missing:
    raise SystemExit('unsupported upstream framework(s) missing from iOS SDK: ' + ', '.join(missing))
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
    smoke="$(mktemp -d "/tmp/agy-smoke.XXXXXX")"
    cp -R "${stage:?}${LUROS_PREFIX}/usr" "${smoke:?}/"
    PATH=/usr/bin:/bin "${smoke:?}/usr/bin/agy" --version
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
