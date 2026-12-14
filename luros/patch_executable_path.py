"""Restore os.Executable on iOS for Antigravity CLI arm64 builds.

The patch locates Go's runtime.sysargs and the libc stubs from the Mach-O /
pclntab metadata of the downloaded release, instead of relying on fixed
offsets from one upstream version. The archive digest is still verified by
build.sh before this script runs.
"""

import struct
import sys

EXECUTABLE_PREFIX = b'executable_path='
PATH_API_NAME = b'_NSGetExecutablePath\0'
PATCH_PROLOGUE = 24
PATCH_SIZE = 192
STUB_NAMES = ('_malloc', '_free', '_dlsym', '_strlen')


def call(pc, target):
    delta = target - pc
    if delta % 4 or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError(f'BL target out of range: {pc:#x} -> {target:#x}')
    return 0x94000000 | ((delta // 4) & 0x3FFFFFF)


def enc_adr(rd, pc, target):
    delta = target - pc
    if delta % 4 or not -(1 << 20) <= delta < (1 << 20):
        raise ValueError(f'ADR target out of range: {pc:#x} -> {target:#x}')
    imm = delta
    return 0x10000000 | ((imm & 3) << 29) | (((imm >> 2) & 0x7FFFF) << 5) | rd


def enc_adrp(rd, pc, target):
    delta = (target & ~0xFFF) - (pc & ~0xFFF)
    imm = delta >> 12
    if not -(1 << 20) <= imm < (1 << 20):
        raise ValueError(f'ADRP target out of range: {pc:#x} -> {target:#x}')
    return 0x90000000 | ((imm & 3) << 29) | (((imm >> 2) & 0x7FFFF) << 5) | rd


def enc_add_imm(rd, rn, imm):
    if not 0 <= imm < 4096:
        raise ValueError(f'ADD immediate out of range: {imm:#x}')
    return 0x91000000 | ((imm & 0xFFF) << 10) | (rn << 5) | rd


def parse_macho(data):
    if len(data) < 32:
        raise SystemExit('unsupported agy binary: truncated Mach-O')
    magic, cputype = struct.unpack_from('<Ii', data, 0)
    if magic != 0xFEEDFACF or cputype != 0x0100000C:
        raise SystemExit('unsupported agy binary: expected thin arm64 Mach-O')
    ncmds = struct.unpack_from('<I', data, 16)[0]
    off = 32
    sections = {}
    symtab = None
    indirect = None
    header_end = 0
    for _ in range(ncmds):
        if off + 8 > len(data):
            raise SystemExit('unsupported agy binary: truncated load command')
        cmd, size = struct.unpack_from('<II', data, off)
        if size < 8 or off + size > len(data):
            raise SystemExit(f'unsupported agy binary: invalid load command at {off:#x}')
        if cmd == 0x19:  # LC_SEGMENT_64
            segname = data[off + 8:off + 24].split(b'\0', 1)[0].decode('ascii', 'replace')
            nsects = struct.unpack_from('<I', data, off + 64)[0]
            if off + 72 + nsects * 80 > off + size:
                raise SystemExit('unsupported agy binary: invalid segment sections')
            for i in range(nsects):
                s = off + 72 + i * 80
                sectname = data[s:s + 16].split(b'\0', 1)[0].decode('ascii', 'replace')
                seg = data[s + 16:s + 32].split(b'\0', 1)[0].decode('ascii', 'replace')
                addr, sz = struct.unpack_from('<QQ', data, s + 32)
                soff, salign, sreloff, snreloc, sflags, sres1, sres2, sres3 = struct.unpack_from('<IIIIIIII', data, s + 48)
                sections[(seg, sectname)] = {
                    'addr': addr, 'size': sz, 'offset': soff,
                    'flags': sflags, 'res1': sres1, 'res2': sres2,
                }
        elif cmd == 0x2:  # LC_SYMTAB
            symtab = struct.unpack_from('<IIII', data, off + 8)
        elif cmd == 0xB:  # LC_DYSYMTAB
            indirect = struct.unpack_from('<II', data, off + 56)
        off += size
    header_end = off
    if not symtab or not indirect:
        raise SystemExit('unsupported agy binary: missing symbol tables')
    if ('__TEXT', '__text') not in sections:
        raise SystemExit('unsupported agy binary: missing __TEXT,__text')
    if ('__TEXT', '__stubs') not in sections:
        raise SystemExit('unsupported agy binary: missing __TEXT,__stubs')
    return sections, symtab, indirect, header_end


def read_cstr(data, offset):
    if offset < 0 or offset >= len(data):
        raise ValueError('string offset out of range')
    end = data.find(b'\0', offset)
    if end < 0:
        raise ValueError('unterminated string')
    return data[offset:end]


def map_stubs(data, sections, symtab, indirect):
    symoff, nsyms, stroff, strsize = symtab
    indoff, nindirect = indirect
    stubs = sections[('__TEXT', '__stubs')]
    stub_size = stubs['res2'] or 12
    if stub_size < 4:
        raise SystemExit(f'unsupported agy binary: invalid stub size {stub_size}')
    count = stubs['size'] // stub_size
    first = stubs['res1']
    if indoff + (first + count) * 4 > len(data) or stroff + strsize > len(data):
        raise SystemExit('unsupported agy binary: invalid indirect symbol table')
    mapping = {}
    for i in range(count):
        sym_index = struct.unpack_from('<I', data, indoff + (first + i) * 4)[0]
        if sym_index & 0xC0000000:
            continue
        if sym_index >= nsyms or symoff + sym_index * 16 + 16 > len(data):
            continue
        strx = struct.unpack_from('<I', data, symoff + sym_index * 16)[0]
        if strx >= strsize:
            continue
        try:
            name = read_cstr(data, stroff + strx).decode('utf-8', 'replace')
        except ValueError:
            continue
        mapping[name] = stubs['offset'] + i * stub_size
    missing = [name for name in STUB_NAMES if name not in mapping]
    if missing:
        raise SystemExit(f'unsupported agy binary: missing import stubs {missing}')
    return mapping


def find_sysargs(data, text):
    magic = b'\xf1\xff\xff\xff'
    search = 0
    while True:
        idx = data.find(magic, search)
        if idx < 0:
            break
        search = idx + 4
        if idx + 72 > len(data) or data[idx + 7] != 8:
            continue
        try:
            nfunc, nfiles, text_start, fn_off, cu_off, ft_off, pctab_off, pcln_off = struct.unpack_from('<8Q', data, idx + 8)
        except struct.error:
            continue
        if not (1000 <= nfunc <= 5_000_000):
            continue
        funcbase = idx + pcln_off
        namebase = idx + fn_off
        if funcbase + (nfunc + 1) * 8 > len(data) or namebase >= len(data):
            continue
        try:
            for i in range(nfunc):
                entry_off, func_off = struct.unpack_from('<II', data, funcbase + i * 8)
                func_off_abs = funcbase + func_off
                if func_off_abs + 8 > len(data):
                    raise ValueError('bad func offset')
                name_off = struct.unpack_from('<i', data, func_off_abs + 4)[0]
                name = read_cstr(data, namebase + name_off)
                if name == b'runtime.sysargs':
                    next_off = struct.unpack_from('<I', data, funcbase + (i + 1) * 8)[0]
                    if next_off <= entry_off:
                        raise ValueError('bad function extent')
                    entry_file = text['offset'] + entry_off
                    if entry_off >= text['size'] or entry_file + PATCH_PROLOGUE + PATCH_SIZE > len(data):
                        raise ValueError('sysargs outside text')
                    return entry_file, next_off - entry_off
        except (struct.error, ValueError):
            continue
    raise SystemExit('unsupported agy binary: Go runtime.sysargs not found')


def find_prefix(data, text_offset, header_end):
    preferred = text_offset - 0x20
    if preferred >= header_end and data[preferred:preferred + 16] in (b'\0' * 16, EXECUTABLE_PREFIX):
        return preferred
    for off in range(text_offset - 0x10, max(text_offset - 0x400, header_end) - 1, -8):
        if data[off:off + 16] == b'\0' * 16:
            return off
    raise SystemExit('unsupported agy binary: no 16-byte padding before __text')


def build_words(patch_file, prefix_file, path_name_file, stub_files, base):
    patch_vm = base + patch_file
    words = []

    def add(word):
        words.append(word & 0xFFFFFFFF)

    add(0xD10043FF)  # sub sp, sp, #0x10
    add(0x91000402)  # add x2, x0, #1
    add(0xF8627823)  # ldr x3, [x1, x2, lsl #3]
    add(0x91000442)  # add x2, x2, #1
    add(0xB5FFFFC3)  # cbnz x3, loop
    add(0xF8627820)  # ldr x0, [x1, x2, lsl #3]
    add(0xB4000200)  # cbz x0, fallback
    add(0xF90013E0)  # str x0, [sp, #0x20]
    add(call(patch_vm + len(words) * 4, base + stub_files['_strlen']))
    add(0xF94013E2)  # ldr x2, [sp, #0x20]
    add(0xB4000180)  # cbz x0, fallback
    add(0xF100401F)  # cmp x0, #0x10
    add(0x54000443)  # b.lo commit
    add(0xA9401043)  # ldp x3, x4, [x2]
    add(enc_adr(9, patch_vm + len(words) * 4, base + prefix_file))
    add(0xA9402929)  # ldp x9, x10, [x9]
    add(0xEB09007F)  # cmp x3, x9
    add(0xFA4A0080)  # ccmp x4, x10, #0, eq
    add(0x54000381)  # b.ne commit
    add(0x91004042)  # add x2, x2, #0x10
    add(0xF1004000)  # subs x0, x0, #0x10
    add(0x54000321)  # b.ne commit
    add(0x52820000)  # mov w0, #0x1000
    add(call(patch_vm + len(words) * 4, base + stub_files['_malloc']))
    add(0xB4000280)  # cbz x0, cleanup_fail
    add(0xF90013E0)  # str x0, [sp, #0x20]
    add(0x92800020)  # mov x0, #-2 (RTLD_DEFAULT)
    add(enc_adrp(1, patch_vm + len(words) * 4, base + path_name_file))
    add(enc_add_imm(1, 1, (base + path_name_file) & 0xFFF))
    add(call(patch_vm + len(words) * 4, base + stub_files['_dlsym']))
    add(0xB4000180)  # cbz x0, cleanup
    add(0xAA0003E9)  # mov x9, x0
    add(0xF94013E0)  # ldr x0, [sp, #0x20]
    add(0x5282000A)  # mov w10, #0x1000
    add(0xB9002BEA)  # str w10, [sp, #0x28]
    add(0x9100A3E1)  # add x1, sp, #0x28
    add(0xD63F0120)  # blr x9
    add(0x350000A0)  # cbnz w0, cleanup
    add(0xF94013E0)  # ldr x0, [sp, #0x20]
    add(call(patch_vm + len(words) * 4, base + stub_files['_strlen']))
    add(0xF94013E2)  # ldr x2, [sp, #0x20]
    add(0x14000005)  # b commit
    add(0xF94013E0)  # cleanup: ldr x0, [sp, #0x20]
    add(call(patch_vm + len(words) * 4, base + stub_files['_free']))
    add(0xAA1F03E0)  # mov x0, xzr
    add(0xAA1F03E2)  # mov x2, xzr
    add(0x910043FF)  # add sp, sp, #0x10
    add(0xD503201F)  # nop
    if len(words) * 4 != PATCH_SIZE:
        raise SystemExit(f'internal error: patch length is {len(words) * 4}')
    return words


def locate(data):
    sections, symtab, indirect, header_end = parse_macho(data)
    text = sections[('__TEXT', '__text')]
    base = text['addr'] - text['offset']
    stubs = map_stubs(data, sections, symtab, indirect)
    entry_file, func_size = find_sysargs(data, text)
    if func_size < PATCH_PROLOGUE + PATCH_SIZE:
        raise SystemExit(f'unsupported agy binary: runtime.sysargs is too small ({func_size:#x})')
    prologue = struct.unpack_from('<6I', data, entry_file)
    if (prologue[0] != 0xF9400B90 or prologue[1] != 0xEB3063FF or
            (prologue[2] & 0xFF00001F) != 0x54000009 or
            prologue[3:] != (0xF81E0FFE, 0xF81F83FD, 0xD10023FD)):
        raise SystemExit(f'unsupported agy binary: unexpected runtime.sysargs prologue {prologue!r}')
    patch_file = entry_file + PATCH_PROLOGUE
    site = struct.unpack_from('<II', data, patch_file)
    if site == (0x91000402, 0x14000002):
        already_patched = False
    elif site == (0xD10043FF, 0x91000402):
        already_patched = True
    else:
        raise SystemExit('unsupported agy binary: unexpected runtime.sysargs patch site')
    prefix_file = find_prefix(data, text['offset'], header_end)
    path_name_file = data.find(PATH_API_NAME)
    if path_name_file < 0:
        raise SystemExit('unsupported agy binary: _NSGetExecutablePath string not found')
    words = build_words(patch_file, prefix_file, path_name_file, stubs, base)
    return {
        'patch_file': patch_file,
        'prefix_file': prefix_file,
        'path_name_file': path_name_file,
        'stubs': stubs,
        'words': words,
        'base': base,
        'already_patched': already_patched,
    }


def patch(path, dry_run=False, verify=False):
    with open(path, 'rb') as f:
        data = f.read()
    plan = locate(data)
    patch_bytes = struct.pack(f'<{len(plan["words"])}I', *plan['words'])
    print(f'located runtime.sysargs at {plan["patch_file"]:#x}, '
          f'prefix {plan["prefix_file"]:#x}, path string {plan["path_name_file"]:#x}')
    if dry_run:
        return plan
    if verify or plan['already_patched']:
        if not plan['already_patched']:
            raise SystemExit('verification failed: binary is not patched')
        if data[plan['patch_file']:plan['patch_file'] + PATCH_SIZE] != patch_bytes:
            raise SystemExit('verification failed: runtime.sysargs patch bytes differ')
        if data[plan['prefix_file']:plan['prefix_file'] + len(EXECUTABLE_PREFIX)] != EXECUTABLE_PREFIX:
            raise SystemExit('verification failed: executable_path prefix missing')
        print('verified patched runtime.sysargs and executable_path prefix')
        return plan
    with open(path, 'r+b') as f:
        f.seek(plan['prefix_file'])
        f.write(EXECUTABLE_PREFIX)
        f.seek(plan['patch_file'])
        f.write(patch_bytes)
    print('patched runtime.sysargs and executable_path prefix')
    return plan


if __name__ == '__main__':
    if len(sys.argv) not in (2, 3) or (len(sys.argv) == 3 and sys.argv[2] not in ('--dry-run', '--verify')):
        raise SystemExit('usage: patch_executable_path.py <agy-binary> [--dry-run|--verify]')
    mode = sys.argv[2] if len(sys.argv) == 3 else None
    patch(sys.argv[1], dry_run=mode == '--dry-run', verify=mode == '--verify')
