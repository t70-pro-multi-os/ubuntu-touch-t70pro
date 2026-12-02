// SPDX-License-Identifier: GPL-3.0-or-later
/*
 * The kernel's static user-mode helper (CONFIG_STATIC_USERMODEHELPER_PATH,
 * kernel t70pro-halium.config): the kernel runs this program for every
 * user-mode helper call, with the caller's argv (argv[0] is the program the
 * caller asked for).
 *
 * GKI leaves the path empty so that no helper runs at all, which also keeps
 * every crash dump from reaching systemd-coredump (core_pattern
 * |/usr/lib/systemd/systemd-coredump ...). This runs exactly that one and
 * refuses every other call (modprobe, request-key, poweroff, ...), so they
 * fail as they do with the empty path.
 */
#include <string.h>
#include <unistd.h>

static const char *const allowed[] = {
	"/usr/lib/systemd/systemd-coredump",
	NULL,
};

int main(int argc, char *argv[])
{
	if (argc < 1 || !argv[0])
		return 1;
	for (const char *const *p = allowed; *p; p++) {
		if (strcmp(argv[0], *p) == 0) {
			execv(*p, argv);
			return 127;
		}
	}
	return 1;
}
