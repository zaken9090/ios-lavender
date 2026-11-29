#!/usr/bin/env python3
"""Apply the android-capture fixes to upstream freedreno libwrap.

Upstream: https://github.com/freedreno/freedreno  (wrap/, commit aa1e03a4, 2020-05-05).
Mesa (25.0.7 and main) does NOT carry libwrap; its decode tools only read .rd files.

Run once on pristine wrap-syscall.c / wrap-util.c (idempotence is checked).
Changes:
  1. ioctl(): upstream "if (ret) return ret;" after install_fd() returned the fd
     number WITHOUT doing the ioctl for every non-kgsl fd (binder, ion, ...). Fixed;
     fd lookup via /proc/self/fd is now done only for KGSL-type (0x09) ioctls, and an
     fd is treated as kgsl only for KGSL-type ioctls (fd reuse safety).
  2. Real recursive pthread lock (blob / surfaceflinger submit from several threads).
  3. GPUOBJ_INFO on an imported (dma-buf / gralloc) object no longer derefs NULL.
  4. file_table 1024 -> 8192 and no assert() abort for big fd numbers; ioctl name
     table 255 -> 256 entries (nr 0xff was out of bounds); more KGSL ioctl names.
  5. WRAP_LOG=<file> sends the verbose ioctl/hexdump log to a file (default stdout),
     WRAP_QUIET=1 drops it entirely.
  6. WRAP_BUF_LEN_CUTOFF=<bytes>: do not dump contents of buffers bigger than this
     (render targets / textures); the buffer holding the submitted IB is always dumped.
  7. rd file opened O_CLOEXEC; ioctl request printed as 32 bit.
  8. real libc functions resolved via dlsym(RTLD_NEXT) first (also lets the same
     source build on glibc for the host self-test, see ../selftest/).
  9. WRAP_GATE_FILE=<path>: dump submits only while <path> exists;
     WRAP_MAX_SUBMITS=<n>: stop dumping after n submits (surfaceflinger runs).
"""
import sys, pathlib

d = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else '.')
p = d / 'wrap-syscall.c'
s = p.read_text()
if 'WRAP_BUF_LEN_CUTOFF' in s:
    print('already patched'); sys.exit(0)

def rep(old, new, cnt=1):
    global s
    n = s.count(old)
    if n != cnt:
        sys.exit('patch: expected %d match(es), got %d for:\n%s' % (cnt, n, old))
    s = s.replace(old, new)

# 2 + 5: lock and log redirection
rep('''#ifdef USE_PTHREADS
static pthread_mutex_t l = PTHREAD_RECURSIVE_MUTEX_INITIALIZER;
#define LOCK()   pthread_mutex_lock(&l)
#define UNLOCK() pthread_mutex_unlock(&l)
#else
#define LOCK()
#define UNLOCK()
#endif
''', '''#include <sys/syscall.h>

static pthread_mutex_t l = PTHREAD_RECURSIVE_MUTEX_INITIALIZER_NP;
#define LOCK()   pthread_mutex_lock(&l)
#define UNLOCK() pthread_mutex_unlock(&l)

/* verbose log: $WRAP_LOG file (append) or stdout; $WRAP_QUIET=1 disables */
static int wrap_log_fd = -2;
int wrap_log_printf(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
int wrap_log_printf(const char *fmt, ...)
{
	static int quiet = -1;
	va_list ap;
	int n;

	if (quiet < 0)
		quiet = env2u("WRAP_QUIET");
	if (quiet)
		return 0;
	if (wrap_log_fd == -2) {
		const char *p = getenv("WRAP_LOG");
		wrap_log_fd = 1;
		if (p) {
			/* raw syscall: must not recurse into our own open() */
			int f = syscall(__NR_openat, AT_FDCWD, p,
					O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
			if (f >= 0)
				wrap_log_fd = f;
		}
	}
	va_start(ap, fmt);
	n = vdprintf(wrap_log_fd, fmt, ap);
	va_end(ap);
	return n;
}
#define printf wrap_log_printf
''')

# 4: table sizes, more ioctl names
rep('ioctl_info[_IOC_NR(0xffffffff)];', 'ioctl_info[_IOC_NR(0xffffffff) + 1];')
rep('''				IOCTL_INFO(IOCTL_KGSL_GPU_COMMAND),
		},
};''', '''				IOCTL_INFO(IOCTL_KGSL_GPU_COMMAND),
				IOCTL_INFO(IOCTL_KGSL_SETPROPERTY),
				IOCTL_INFO(IOCTL_KGSL_GPUMEM_GET_INFO),
				IOCTL_INFO(IOCTL_KGSL_GPUMEM_SYNC_CACHE),
				IOCTL_INFO(IOCTL_KGSL_SYNCSOURCE_CREATE_FENCE),
				IOCTL_INFO(IOCTL_KGSL_SYNCSOURCE_SIGNAL_FENCE),
				IOCTL_INFO(IOCTL_KGSL_GPUOBJ_IMPORT),
				IOCTL_INFO(IOCTL_KGSL_GPUOBJ_SYNC),
				IOCTL_INFO(IOCTL_KGSL_GPUOBJ_SET_INFO),
		},
};''')
rep('} file_table[1024];', '} file_table[8192];')
rep('''static int install_fd(const char *path, int fd)
{
	assert(fd < ARRAY_SIZE(file_table));''', '''static int install_fd(const char *path, int fd)
{
	if ((fd < 0) || (fd >= ARRAY_SIZE(file_table)))
		return fd;''')

# 6: buffer cutoff in both dump paths
helper = '''
/* $WRAP_BUF_LEN_CUTOFF: skip contents of buffers larger than this (0 = dump all) */
static void dump_buffers_for_ib(uint64_t ib_gpuaddr)
{
	static unsigned int cutoff = ~0u;
	struct buffer *other_buf = NULL;

	if (cutoff == ~0u)
		cutoff = env2u("WRAP_BUF_LEN_CUTOFF");

	list_for_each_entry(other_buf, &buffers_of_interest, node) {
		if (other_buf && other_buf->hostptr && !other_buf->dumped) {
			uint32_t len = other_buf->len;
			int has_ib = (other_buf->gpuaddr <= ib_gpuaddr) &&
				(ib_gpuaddr < other_buf->gpuaddr + len);
			if (cutoff && (len > cutoff) && !has_ib)
				continue;
			log_gpuaddr(other_buf->gpuaddr, len);
			rd_write_section(RD_BUFFER_CONTENTS,
					other_buf->hostptr, len);
			other_buf->dumped = 1;
		}
	}
}
'''
rep('''static void dump_ib_prep(void)
{
	struct buffer *other_buf;''', helper + '''
static void dump_ib_prep(void)
{
	struct buffer *other_buf = NULL;''')
old_loop = '''		list_for_each_entry(other_buf, &buffers_of_interest, node) {
			if (other_buf && other_buf->hostptr && !other_buf->dumped) {
				uint32_t len = other_buf->len;
				log_gpuaddr(other_buf->gpuaddr, len);
				rd_write_section(RD_BUFFER_CONTENTS,
						other_buf->hostptr, len);
				other_buf->dumped = 1;
			}
		}
'''
i = s.index(old_loop)
s = s[:i] + '\t\tdump_buffers_for_ib(ibdesc->gpuaddr);\n' + s[i + len(old_loop):]
i = s.index(old_loop)
s = s[:i] + '\t\tdump_buffers_for_ib(cmd->gpuaddr);\n' + s[i + len(old_loop):]
rep('''		struct buffer *other_buf;
		uint32_t off = ibdesc->gpuaddr - buf->gpuaddr;''', '''		uint32_t off = ibdesc->gpuaddr - buf->gpuaddr;''')
rep('''		struct buffer *other_buf;
		uint32_t sizedwords = cmd->size / 4;''', '''		uint32_t sizedwords = cmd->size / 4;''')

# 9: capture gate + submit limit (for long-running processes like surfaceflinger)
rep('''static void dump_ib_prep(void)
{
	struct buffer *other_buf = NULL;
''', '''/* $WRAP_GATE_FILE: dump submits only while this file exists;
 * $WRAP_MAX_SUBMITS: stop dumping after this many dumped submits (0 = no limit)
 */
static int dump_this_submit = 1;
static void update_dump_gate(void)
{
	static int init = 0;
	static const char *gate = NULL;
	static unsigned int max = 0, count = 0;

	if (!init) {
		gate = getenv("WRAP_GATE_FILE");
		max = env2u("WRAP_MAX_SUBMITS");
		init = 1;
	}
	dump_this_submit = 1;
	if (gate && access(gate, F_OK))
		dump_this_submit = 0;
	if (max && (count >= max))
		dump_this_submit = 0;
	if (dump_this_submit)
		count++;
}

static void dump_ib_prep(void)
{
	struct buffer *other_buf = NULL;

	update_dump_gate();
''')
rep('''	struct buffer *buf = find_buffer(NULL, ibdesc->gpuaddr, 0, 0, 0);
	if (buf && buf->hostptr) {''', '''	struct buffer *buf = find_buffer(NULL, ibdesc->gpuaddr, 0, 0, 0);
	if (buf && buf->hostptr && dump_this_submit) {''')
rep('''	struct buffer *buf = find_buffer(NULL, cmd->gpuaddr, 0, 0, 0);
	if (buf && buf->hostptr) {''', '''	struct buffer *buf = find_buffer(NULL, cmd->gpuaddr, 0, 0, 0);
	if (buf && buf->hostptr && dump_this_submit) {''')

# 3: imported objects have no registered buffer
rep('''#ifdef FAKE
	param->size = buf->len;
	param->gpuaddr = alloc_gpuaddr(ALIGN(buf->len, 0x1000));
	param->va_addr = param->gpuaddr;
	param->va_len = buf->len;
#endif''', '''#ifdef FAKE
	if (buf) {
		param->size = buf->len;
		param->gpuaddr = alloc_gpuaddr(ALIGN(buf->len, 0x1000));
		param->va_addr = param->gpuaddr;
		param->va_len = buf->len;
	}
#endif''')
rep('''	printf("\\t\\tgpuaddr:\\t%08lx\\n", param->gpuaddr);
	buf->gpuaddr = param->gpuaddr;
	buf->offset = param->gpuaddr;
}''', '''	printf("\\t\\tgpuaddr:\\t%08lx\\n", param->gpuaddr);
	if (buf) {
		buf->gpuaddr = param->gpuaddr;
		buf->offset = param->gpuaddr;
	} else {
		printf("\\t\\t(not a wrapped alloc, e.g. GPUOBJ_IMPORT dma-buf)\\n");
	}
}''')

# 1 + 7: ioctl entry
rep('''		va_start(args, request);''', '''		va_start(args, request_);''')
rep('''int ioctl(int fd, int request, ...)
{
	int ioc_size = _IOC_SIZE(request);
	int ret;
	PROLOG(ioctl);
	void *ptr;
''', '''#ifdef __BIONIC__
int ioctl(int fd, int request_, ...)
#else
int ioctl(int fd, unsigned long request_, ...)   /* glibc host test build */
#endif
{
	unsigned int request = (unsigned int)request_;
	int ioc_size = _IOC_SIZE(request);
	int ret, is_kgsl;
	PROLOG(ioctl);
	void *ptr;
''')
rep('''	if (!get_kgsl_info(fd)) {
		char path[64];
		char buf[256];
		int ret;

		sprintf(path, "/proc/self/fd/%d", fd);

		ret = readlink(path, buf, sizeof(buf));
		if (ret > 0) {
			buf[ret] = '\\0';
			ret = install_fd(buf, fd);
			if (ret)
				return ret;
		}
	}

	if (get_kgsl_info(fd))
		kgsl_ioctl_pre(fd, request, ptr);''', '''	/* open() may have bypassed us (__open_2, libc-internal calls): find
	 * kgsl fds by path, but only look at KGSL-type ioctls
	 */
	if ((_IOC_TYPE(request) == KGSL_IOC_TYPE) && !get_kgsl_info(fd)) {
		char path[64];
		char buf[256];
		int n;

		sprintf(path, "/proc/self/fd/%d", fd);

		n = readlink(path, buf, sizeof(buf) - 1);
		if (n > 0) {
			buf[n] = '\\0';
			install_fd(buf, fd);
		}
	}
	is_kgsl = get_kgsl_info(fd) && (_IOC_TYPE(request) == KGSL_IOC_TYPE);

	if (is_kgsl)
		kgsl_ioctl_pre(fd, request, ptr);''')
rep('''		printf("> [%4d]         : <unknown> (%08lx)\\n", fd, (long)request);''',
    '''		printf("> [%4d]         : <unknown> (%08x)\\n", fd, request);''')
rep('''	if ((_IOC_NR(request) == _IOC_NR(IOCTL_KGSL_RINGBUFFER_ISSUEIBCMDS)) &&
			get_kgsl_info(fd) && wrap_safe()) {''', '''	if ((_IOC_NR(request) == _IOC_NR(IOCTL_KGSL_RINGBUFFER_ISSUEIBCMDS)) &&
			is_kgsl && wrap_safe()) {''', 2)
rep('''			get_kgsl_info(fd) && (wrap_gpu_id() || wrap_gmem_size())) {''',
    '''			is_kgsl && (wrap_gpu_id() || wrap_gmem_size())) {''')
rep('''	if (get_kgsl_info(fd))
		kgsl_ioctl_post(fd, request, ptr, ret);
	else
		printf("< [%4d]         : <unknown> (%08lx) (%d)\\n", fd, (long)request, ret);''',
    '''	if (is_kgsl)
		kgsl_ioctl_post(fd, request, ptr, ret);
	else
		printf("< [%4d]         : <unknown> (%08x) (%d)\\n", fd, request, ret);''')
p.write_text(s)

u = d / 'wrap-util.c'
t = u.read_text()
o = 'fd = open(buf, O_WRONLY| O_TRUNC | O_CREAT, 0644);'
if t.count(o) != 1:
    sys.exit('patch: wrap-util.c open() not found')
t = t.replace(o, 'fd = open(buf, O_WRONLY | O_TRUNC | O_CREAT | O_CLOEXEC, 0644);\n\tif (fd < 0)\n\t\tfprintf(stderr, "libwrap: cannot create %s: %s\\n", buf, strerror(errno));')
# resolve the real libc symbol with RTLD_NEXT first (works on bionic and glibc)
o2 = '''	void *func;

#ifndef BIONIC'''
if t.count(o2) != 1:
    sys.exit('patch: wrap-util.c dlsym helper not found')
t = t.replace(o2, '''	void *func;

	func = dlsym(RTLD_NEXT, name);
	if (func)
		return func;

#ifndef BIONIC''')
u.write_text(t)
print('patched')
