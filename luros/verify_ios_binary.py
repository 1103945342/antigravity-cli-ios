#!/usr/bin/env python3
"""Validate the packaged iOS CLI without executing it on the build host."""

import struct
import sys

DYLIB_COMMANDS = {0x0C, 0x18, 0x1F, 0x20, 0x23, 0x80000018, 0x8000001F, 0x80000023}
STUB_POLICIES = {
    b'_AXIsProcessTrusted': b'\x00\x00\x80\x52\xc0\x03\x5f\xd6\x1f\x20\x03\xd5',
    b'_CGPreflightScreenCaptureAccess': b'\x00\x00\x80\x52\xc0\x03\x5f\xd6\x1f\x20\x03\xd5',
    b'_CGRequestScreenCaptureAccess': b'\xc0\x03\x5f\xd6\x1f\x20\x03\xd5\x1f\x20\x03\xd5',
}


def check_platforms(path):
    with open(path, 'rb') as f:
        data = f.read()
    magic = struct.unpack_from('>I', data, 0)[0]
    if magic == 0xCAFEBABE:
        count = struct.unpack_from('>I', data, 4)[0]
        offsets = [struct.unpack_from('>IIIII', data, 8 + i * 20)[2] for i in range(count)]
    else:
        offsets = [0]
    for off in offsets:
        if struct.unpack_from('<I', data, off)[0] != 0xFEEDFACF:
            raise SystemExit('not a 64-bit Mach-O: ' + path)
        ncmds = struct.unpack_from('<I', data, off + 16)[0]
        cur = off + 32
        platform = None
        for _ in range(ncmds):
            cmd, size = struct.unpack_from('<II', data, cur)
            if size < 8:
                raise SystemExit(f'{path}: invalid load command')
            if cmd == 0x32:
                platform = struct.unpack_from('<I', data, cur + 8)[0]
            cur += size
        if platform != 2:
            raise SystemExit(f'{path}: expected iOS platform, got {platform}')


def check_cli(path):
    with open(path, 'rb') as f:
        cli = f.read()
    if struct.unpack_from('<I', cli, 0)[0] != 0xFEEDFACF:
        raise SystemExit('CLI is not a thin 64-bit Mach-O')
    ncmds = struct.unpack_from('<I', cli, 16)[0]
    cur = 32
    sections = {}
    symtab = indirect = None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', cli, cur)
        if size < 8:
            raise SystemExit('CLI: invalid load command')
        if cmd in DYLIB_COMMANDS:
            name_off = struct.unpack_from('<I', cli, cur + 8)[0]
            name = cli[cur + name_off:cur + size].split(b'\0', 1)[0]
            if b'/Versions/' in name:
                raise SystemExit('unrewritten macOS framework path: ' + name.decode())
            if b'ApplicationServices.framework' in name and cmd != 0x80000018:
                raise SystemExit('ApplicationServices must be a weak dependency')
        elif cmd == 0x19:
            nsects = struct.unpack_from('<I', cli, cur + 64)[0]
            for i in range(nsects):
                s = cur + 72 + i * 80
                sect = cli[s:s + 16].split(b'\0', 1)[0]
                seg = cli[s + 16:s + 32].split(b'\0', 1)[0]
                addr, sz = struct.unpack_from('<QQ', cli, s + 32)
                soff, align, reloff, nreloc, flags, res1, res2, res3 = struct.unpack_from('<IIIIIIII', cli, s + 48)
                sections[(seg, sect)] = (soff, sz, res1, res2)
        elif cmd == 0x2:
            symtab = struct.unpack_from('<IIII', cli, cur + 8)
        elif cmd == 0xB:
            indirect = struct.unpack_from('<II', cli, cur + 56)
        cur += size
    if symtab and indirect and (b'__TEXT', b'__stubs') in sections:
        symoff, nsyms, stroff, strsize = symtab
        indoff, nindirect = indirect
        soff, ssize, res1, res2 = sections[(b'__TEXT', b'__stubs')]
        stub_size = res2 or 12
        for i in range(ssize // stub_size):
            si = struct.unpack_from('<I', cli, indoff + (res1 + i) * 4)[0]
            if si & 0xC0000000 or si >= nsyms:
                continue
            strx = struct.unpack_from('<I', cli, symoff + si * 16)[0]
            if strx >= strsize:
                continue
            end = cli.find(b'\0', stroff + strx)
            name = cli[stroff + strx:end]
            policy = STUB_POLICIES.get(name)
            if policy is None:
                continue
            got = cli[soff + i * stub_size:soff + i * stub_size + len(policy)]
            if got != policy:
                raise SystemExit('missing macOS-only stub patch: ' + name.decode())


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: verify_ios_binary.py <launcher> <cli>')
    check_platforms(sys.argv[1])
    check_platforms(sys.argv[2])
    check_cli(sys.argv[2])
    print('Mach-O iOS platforms, framework paths and compatibility stubs verified')
