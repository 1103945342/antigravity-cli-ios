"""Restore os.Executable on iOS for the pinned agy 1.5.25 arm64 build."""

import struct
import sys

OFFSET = 0x4C618  # runtime.sysargs, just after its stack-frame prologue
PREFIX = 0x1160  # unused header padding, before __TEXT,__text at 0x1180
EXPECTED = bytes.fromhex(
    '020400910200001442040091437c4093237863f8a3ffffb542040091427c4093'
    '207862f8e00b00f9c48200947bbf07b0606700f95bc207d0619343b961000035'
    'e20b40f9060000147bbf07b0616340f916180194e20b40f9220700a97bbf07b0'
    '626300f91f4000f1cb020054410c40a9a40c8fd2a46cacf2a48ecef2244cecf2'
    '3f0004ebe1179f9a84ad8cd2e40baef2248ccef204ade7f27f0004ebe3179f9a'
    '2100038ae1000036004000d1e10300cb21fc7f9321007c924100018be20301aa'
)

# AArch64, assembled at VM address 0x10004c618. Output matches the
# original ABI at 0x10004c6d8: x0 = byte length, x2 = pointer, original SP.
# Subtract another 16 from SP before calling C, protecting the Go saved FP
# below its SP. Scratch buffer pointer and uint32_t size are at SP+32/+40.
# Original non-empty Apple vector paths win; strip exactly executable_path=.
# Otherwise resolve _NSGetExecutablePath via dlsym(RTLD_DEFAULT, ...).
# The malloc buffer lives for the process on success (Go keeps a string view).
# Encode external BL instructions from their actual PC; the linked stubs
# must be entered at their first instruction (which loads the stub context).
def call(pc, target):
    delta = target - pc
    if delta % 4 or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError('AArch64 BL target out of range')
    return 0x94000000 | ((delta // 4) & 0x3FFFFFF)


WORDS = (
    0xd10043ff, 0x91000402,                        # sub sp; skip argv
    0xf8627823, 0x91000442, 0xb5ffffc3,             # scan envp to NULL
    0xf8627820, 0xb4000200,                        # load apple[0]; cbz fallback
    0xf90013e0, call(0x4c638, 0x4375570), 0xf94013e2, 0xb4000180, # strlen; empty -> fallback
    0xf100401f, 0x54000443, 0xa9401043,             # short path -> commit
    0x10da5889, 0xa9402929,                        # adr prefix; load two words
    0xeb09007f, 0xfa4a0080, 0x54000381,             # compare; mismatch -> commit
    0x91004042, 0xf1004000, 0x54000321,             # skip prefix; valid -> commit
    0x52820000, call(0x4c674, 0x43752dc), 0xb4000280, 0xf90013e0, # fallback: malloc(4096)
    0x92800020, 0x9006d281, 0x9117c021, call(0x4c68c, 0x4375534), # dlsym(-2, path API name)
    0xb4000180, 0xaa0003e9, 0xf94013e0,             # missing API -> cleanup
    0x5282000a, 0xb9002bea, 0x9100a3e1, 0xd63f0120, # call API(buffer, &size)
    0x350000a0, 0xf94013e0, call(0x4c6b4, 0x4375570), 0xf94013e2, # strlen on success
    0x14000005,                                    # commit
    0xf94013e0, call(0x4c6c4, 0x43752e8),           # cleanup: free(buffer)
    0xaa1f03e0, 0xaa1f03e2,                        # failure: preserve empty result
    0x910043ff, 0xd503201f,                        # commit: restore Go SP
)


def patch(path):
    replacement = struct.pack(f'<{len(WORDS)}I', *WORDS)
    if len(replacement) != len(EXPECTED):
        raise SystemExit('unexpected sysargs patch length')
    checks = (
        (OFFSET, EXPECTED),
        (PREFIX, bytes(16)),
        (0xDA9C5F0, b'_NSGetExecutablePath\0'),
    )
    with open(path, 'r+b') as f:
        for offset, expected in checks:
            f.seek(offset)
            if f.read(len(expected)) != expected:
                raise SystemExit(f'unsupported agy binary: mismatch at {offset:#x}')
        f.seek(PREFIX)
        f.write(b'executable_path=')
        f.seek(OFFSET)
        f.write(replacement)


if __name__ == '__main__':
    patch(sys.argv[1])
