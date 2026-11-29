/*
 * peek: read-only physical register reader for the one-time Android capture
 * (system-capture.sh). Static arm64 binary, no libraries needed on the phone.
 *
 *   peek ADDR [WORDS]          read WORDS 32-bit words (default 1) at physical ADDR
 *   peek -f LISTFILE           read every range in LISTFILE ("-" = stdin)
 *
 * List file, one command per line, '#' starts a comment:
 *   base ADDR                  set the base for "r" and "w" lines
 *   r FIRST LAST [label]       register numbers FIRST..LAST (dword offsets, inclusive) from base
 *                              (Adreno style: byte address = base + 4 * reg)
 *   w OFFSET WORDS [label]     WORDS words at base + OFFSET (bytes)
 *   a ADDR WORDS [label]       WORDS words at absolute ADDR
 *   A ADDR BYTES [label]       absolute ADDR, size in bytes (a device-tree "reg" pair)
 * Numbers take 0x (hex) or decimal.
 *
 * Output: "# <label> 0x<addr> <words>" header (flushed and fsync'ed before the
 * first access, so after a hang the last header names the culprit), then
 * "<addr>: w w w w" lines. Errors: "# ERROR ...", bus faults: "# FAULT ...".
 *
 * Read only by construction: the device is opened O_RDONLY and mapped
 * PROT_READ; there is no write path in this program.
 * Every access is one plain 32-bit "dsb sy; ldr w, [x]" (no pair loads, no writeback):
 * some SDM660 blocks (the GPU SMMU global space) are emulated by the
 * hypervisor and only decode such accesses.
 *
 * Env: PEEK_DEV (default /dev/mem; a regular file for testing),
 *      PEEK_MAX (max words per range, default 0x4000 = 64 KiB).
 * Exit: 0 all ranges read, 1 usage, 2 some ranges failed, 3 device not openable.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <setjmp.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

static sigjmp_buf jb;
static volatile sig_atomic_t armed;
static int fd = -1;
static uint64_t pgsz = 4096;
static unsigned long maxw = 0x4000;
static int nerr;

static void onfault(int sig)
{
	if (armed)
		siglongjmp(jb, sig);
	_exit(128 + sig);
}

static inline uint32_t rd32(const volatile void *p)
{
#if defined(__aarch64__)
	uint32_t v;
	__asm__ volatile("dsb sy\n\tldr %w0, [%1]" : "=r"(v) : "r"(p) : "memory");
	return v;
#else
	return *(const volatile uint32_t *)p;
#endif
}

static void sync_out(void)
{
	fflush(stdout);
	fsync(STDOUT_FILENO); /* fails harmlessly on pipes / ttys */
}

static void dump(uint64_t addr_in, unsigned long words, const char *label)
{
	/* volatile: live across sigsetjmp/siglongjmp */
	volatile uint64_t addr = addr_in;
	volatile unsigned long n = words;

	if (addr & 3) {
		printf("# ERROR %s: address 0x%08llx is not word aligned\n", label,
		       (unsigned long long)addr);
		nerr++;
		sync_out();
		return;
	}
	if (n == 0)
		n = 1;
	if (n > maxw) {
		printf("# NOTE %s: %lu words capped to %lu (PEEK_MAX)\n", label, n, maxw);
		n = maxw;
	}
	printf("# %s 0x%08llx %lu\n", label, (unsigned long long)addr, (unsigned long)n);
	sync_out();

	const uint64_t start = addr & ~(pgsz - 1);
	const uint64_t len = ((addr - start) + (uint64_t)n * 4 + pgsz - 1) & ~(pgsz - 1);
	void *const m = mmap(NULL, (size_t)len, PROT_READ, MAP_SHARED, fd, (off_t)start);
	if (m == MAP_FAILED) {
		printf("# ERROR %s: mmap 0x%08llx+0x%llx: %s\n", label, (unsigned long long)start,
		       (unsigned long long)len, strerror(errno));
		nerr++;
		sync_out();
		return;
	}
	const volatile uint8_t *p = (const volatile uint8_t *)m + (addr - start);
	volatile unsigned long i = 0;
	int sig = sigsetjmp(jb, 1);
	if (sig) {
		armed = 0;
		printf("\n# FAULT %s: signal %d at 0x%08llx\n", label, sig,
		       (unsigned long long)(addr + (uint64_t)i * 4));
		nerr++;
		munmap(m, (size_t)len);
		sync_out();
		return;
	}
	armed = 1;
	for (i = 0; i < n; i++) {
		if (i % 4 == 0) {
			if (i)
				putchar('\n');
			printf("%08llx:", (unsigned long long)(addr + (uint64_t)i * 4));
			fflush(stdout);
		}
		uint32_t v = rd32(p + i * 4);
		printf(" %08x", v);
	}
	armed = 0;
	putchar('\n');
	munmap(m, (size_t)len);
	sync_out();
}

static int num(const char *s, uint64_t *v)
{
	char *e;
	if (!s || !*s)
		return -1;
	errno = 0;
	*v = strtoull(s, &e, 0);
	return (errno || *e) ? -1 : 0;
}

static int run_list(FILE *f, const char *name)
{
	char line[512];
	uint64_t base = 0;
	int ln = 0;
	while (fgets(line, sizeof(line), f)) {
		ln++;
		char *h = strchr(line, '#');
		if (h)
			*h = 0;
		char *save = NULL;
		char *cmd = strtok_r(line, " \t\r\n", &save);
		if (!cmd)
			continue;
		char *a1 = strtok_r(NULL, " \t\r\n", &save);
		char *a2 = strtok_r(NULL, " \t\r\n", &save);
		char *lab = strtok_r(NULL, "\r\n", &save);
		while (lab && (*lab == ' ' || *lab == '\t'))
			lab++;
		char deflab[64];
		snprintf(deflab, sizeof(deflab), "%s:%d", name, ln);
		if (!lab || !*lab)
			lab = deflab;
		uint64_t x = 0, y = 0;
		if (!strcmp(cmd, "base")) {
			if (num(a1, &base)) {
				printf("# ERROR %s:%d: bad base\n", name, ln);
				nerr++;
			}
			continue;
		}
		if (num(a1, &x) || num(a2, &y)) {
			printf("# ERROR %s:%d: bad numbers in '%s' line\n", name, ln, cmd);
			nerr++;
			continue;
		}
		if (!strcmp(cmd, "r")) {
			if (y < x) {
				printf("# ERROR %s:%d: last < first\n", name, ln);
				nerr++;
				continue;
			}
			dump(base + 4 * x, (unsigned long)(y - x + 1), lab);
		} else if (!strcmp(cmd, "w")) {
			dump(base + x, (unsigned long)y, lab);
		} else if (!strcmp(cmd, "a")) {
			dump(x, (unsigned long)y, lab);
		} else if (!strcmp(cmd, "A")) {
			dump(x, (unsigned long)((y + 3) / 4), lab);
		} else {
			printf("# ERROR %s:%d: unknown command '%s'\n", name, ln, cmd);
			nerr++;
		}
	}
	return 0;
}

static void usage(void)
{
	fprintf(stderr, "usage: peek ADDR [WORDS] | peek -f LISTFILE|-   (read only; env PEEK_DEV, PEEK_MAX)\n");
	exit(1);
}

int main(int argc, char **argv)
{
	if (argc < 2)
		usage();
	const char *dev = getenv("PEEK_DEV");
	if (!dev || !*dev)
		dev = "/dev/mem";
	const char *mx = getenv("PEEK_MAX");
	uint64_t v;
	if (mx && !num(mx, &v) && v)
		maxw = (unsigned long)v;
	long ps = sysconf(_SC_PAGESIZE);
	if (ps > 0)
		pgsz = (uint64_t)ps;

	struct sigaction sa;
	memset(&sa, 0, sizeof(sa));
	sa.sa_handler = onfault;
	sigemptyset(&sa.sa_mask);
	sigaction(SIGBUS, &sa, NULL);
	sigaction(SIGSEGV, &sa, NULL);

	fd = open(dev, O_RDONLY | O_SYNC | O_CLOEXEC);
	if (fd < 0) {
		printf("# ERROR open %s: %s\n", dev, strerror(errno));
		fflush(stdout);
		return 3;
	}

	if (!strcmp(argv[1], "-f")) {
		if (argc != 3)
			usage();
		FILE *f = strcmp(argv[2], "-") ? fopen(argv[2], "r") : stdin;
		if (!f) {
			printf("# ERROR open %s: %s\n", argv[2], strerror(errno));
			return 1;
		}
		run_list(f, argv[2]);
		if (f != stdin)
			fclose(f);
	} else {
		uint64_t addr, n = 1;
		if (num(argv[1], &addr) || (argc > 2 && num(argv[2], &n)) || argc > 3)
			usage();
		dump(addr, (unsigned long)n, "peek");
	}
	close(fd);
	return nerr ? 2 : 0;
}
