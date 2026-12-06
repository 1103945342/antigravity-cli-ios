#include <limits.h>
#include <mach-o/dyld.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    (void)argc;
    char image[PATH_MAX];
    uint32_t size = sizeof(image);
    if (_NSGetExecutablePath(image, &size) != 0) {
        fputs("agy: launcher path is too long\n", stderr);
        return 126;
    }

    // Use kernel-visible paths even when the calling shell uses vroot.
    char bin[PATH_MAX];
    if (realpath(image, bin) == NULL) {
        perror("agy: resolve launcher path");
        return 126;
    }
    char *slash = strrchr(bin, '/');
    if (slash == NULL || slash == bin) {
        fputs("agy: cannot locate launcher directory\n", stderr);
        return 126;
    }
    *slash = '\0';

    char payload[PATH_MAX];
    int length = snprintf(payload, sizeof(payload), "%s/../libexec/antigravity/agy", bin);
    if (length < 0 || (size_t)length >= sizeof(payload)) {
        fputs("agy: CLI path is too long\n", stderr);
        return 126;
    }
    char executable[PATH_MAX];
    if (realpath(payload, executable) == NULL) {
        perror("agy: resolve CLI path");
        return 126;
    }

    const char *path = getenv("PATH");
    char *updated = NULL;
    if (asprintf(&updated, "%s%s%s", bin, path && *path ? ":" : "", path ? path : "") < 0) {
        perror("agy: allocate PATH");
        return 126;
    }
    if (setenv("PATH", updated, 1) != 0) {
        perror("agy: set PATH");
        free(updated);
        return 126;
    }
    free(updated);

    execv(executable, argv);
    perror("agy: launch CLI");
    return 126;
}
