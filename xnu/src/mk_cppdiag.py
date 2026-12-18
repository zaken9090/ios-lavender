"""lavender: DIAG lv:cpp - the CPP driven from the host (messages staged word by word).

  lv:cpp boot                       power and firmware
  lv:cpp x0 / x IIIRVVVVVVVV ...    stage words: index (hex), R 0 as is, 1 + the input's address, 2 + the output's
  lv:cpp in W H STRIDE CHROMA       the newest hardware ISP frame's corner into the input buffer
  lv:cpp run N [K]                  the N words as a frame message, K times, and the time
  lv:cpp send 0|1 STRIDE ROWS       the input / output buffer to the host
  lv:cpp dbg N                      1 clear the IRQs before a message, 2 wait before it, 4 check the FIFO oftener, 8 slow words
  lv:cpp off

usage: python mk_cppdiag.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


C = f'{tree}/bsd/dev/sweet_cam.c'
U = f'{tree}/bsd/dev/sweet_usb.c'

patch(C, '''/*
 * lavender (mk_jpeghw.py): the JPEG encoder block. One encode at a time''', r'''/* lavender (mk_cppdiag.py): DIAG */
#define CD_BUF          (4u << 20)
#define CD_N            2048
static uint32_t cd_w[CD_N];
static uint8_t cd_r[CD_N];
static uint64_t cd_pa[2];
static vm_offset_t cd_va[2];
static volatile uint32_t cd_req;
static char cd_cmd[128];

static uint32_t
cd_hex(const char **p, unsigned max)
{
	uint32_t v = 0;
	for (unsigned i = 0; i < max; i++) {
		char c = **p;
		uint32_t d = c >= '0' && c <= '9' ? (uint32_t)(c - '0') : c >= 'a' && c <= 'f' ? (uint32_t)(c - 'a' + 10) : 16;
		if (d == 16) {
			break;
		}
		v = v << 4 | d;
		(*p)++;
	}
	return v;
}

static uint32_t
cd_dec(const char **p)
{
	uint32_t v = 0;
	while (**p == ' ') {
		(*p)++;
	}
	while (**p >= '0' && **p <= '9') {
		v = v * 10 + (uint32_t)(*(*p)++ - '0');
	}
	return v;
}

static void
cd_do(const char *a)
{
	for (unsigned i = 0; i < 2; i++) {
		if (cd_pa[i] == 0) {
			void *va = NULL;
			uint64_t pa = topaz_gpu_pool_alloc(CD_BUF, &va);
			if (pa == 0 || va == NULL || pa + CD_BUF > 0xC0000000ull) {
				printf("LV CPP: no buffer\n");
				return;
			}
			cd_pa[i] = pa;
			cd_va[i] = (vm_offset_t)va;
		}
	}
	if (strncmp(a, "boot", 4) == 0) {
		cp_bad = false;
		printf("LV CPP: boot: %d\n", cp_on());
	} else if (strncmp(a, "off", 3) == 0) {
		cp_off();
	} else if (strncmp(a, "in ", 3) == 0) {
		a += 3;
		uint32_t w = cd_dec(&a), h = cd_dec(&a), st = cd_dec(&a), ch = cd_dec(&a), l = vf_latest;
		if (l >= VF_NB || w > vf_w || h > vf_h || ch + st * h / 2 > CD_BUF) {
			printf("LV CPP: in: no frame or size (%ux%u)\n", vf_w, vf_h);
			return;
		}
		const uint8_t *s = (const uint8_t *)vf_va[l];
		for (uint32_t y = 0; y < h; y++) {
			memcpy((uint8_t *)cd_va[0] + y * st, s + y * vf_w, w);
		}
		for (uint32_t y = 0; y < h / 2; y++) {
			memcpy((uint8_t *)cd_va[0] + ch + y * st, s + vf_w * vf_h + y * vf_w, w);
		}
		memset((void *)cd_va[1], 0x55, CD_BUF);
		OSMemoryBarrier();
		printf("LV CPP: in: %ux%u taken\n", w, h);
	} else if (strncmp(a, "run ", 4) == 0) {
		a += 4;
		uint32_t n = cd_dec(&a), k = cd_dec(&a);
		static uint32_t m[CD_N];
		if (n > CD_N || !cp_on()) {
			printf("LV CPP: run: not up\n");
			return;
		}
		for (uint32_t i = 0; i < n; i++) {
			m[i] = cd_w[i] + (cd_r[i] == 1 ? (uint32_t)cd_pa[0] : cd_r[i] == 2 ? (uint32_t)cd_pa[1] : 0);
		}
		uint32_t bad = 0, odd = cp_odd, i = 0;
		uint64_t t0 = mach_absolute_time(), ns;
		for (; i < (k ? k : 1) && bad < 5; i++) {
			if (!cp_message(6, m, n, 2, 60)) {
				bad++;
				cp_off();
				if (!cp_on()) {
					break;
				}
			}
		}
		absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
		printf("LV CPP: run: dbg %u: %u messages, %u failed, %u odd answers, %llu us each\n", cp_dbg, i, bad, cp_odd - odd,
		    ns / 1000 / (i ? i : 1));
	} else if (strncmp(a, "dbg ", 4) == 0) {
		a += 4;
		cp_dbg = cd_dec(&a);
	} else if (strncmp(a, "send ", 5) == 0) {
		a += 5;
		uint32_t b = cd_dec(&a) & 1, st = cd_dec(&a), rows = cd_dec(&a);
		lv_usb_shot_raw(cd_pa[b], st, rows, st);
	}
}

static void
cd_thread(void *arg __unused, wait_result_t w __unused)
{
	for (;;) {
		if (cd_req) {
			cp_take();
			cd_do(cd_cmd);
			cp_give();
			cd_req = 0;
		}
		IOSleep(5);
	}
}

void lv_cpp_cmd(const char *a);
void
lv_cpp_cmd(const char *a)
{
	static thread_t th;
	if (a[0] == 'x') {
		if (a[1] == '0') {
			bzero(cd_w, sizeof(cd_w));
			bzero(cd_r, sizeof(cd_r));
			return;
		}
		for (a++; *a != 0;) {
			while (*a == ' ') {
				a++;
			}
			if (*a == 0 || *a == '\n') {
				break;
			}
			const char *was = a;
			uint32_t i = cd_hex(&a, 3), r = cd_hex(&a, 1), v = cd_hex(&a, 8);
			if (a - was != 12 || i >= CD_N) {
				printf("LV CPP: x: bad word\n");
				break;
			}
			cd_w[i] = v;
			cd_r[i] = (uint8_t)r;
		}
		return;
	}
	if (th == NULL && kernel_thread_start(cd_thread, NULL, &th) != KERN_SUCCESS) {
		return;
	}
	if (cd_req) {
		printf("LV CPP: busy\n");
		return;
	}
	strlcpy(cd_cmd, a, sizeof(cd_cmd));
	OSMemoryBarrier();
	cd_req = 1;
}

/*
 * lavender (mk_jpeghw.py): the JPEG encoder block. One encode at a time''')

patch(U, '''	} else if (strncmp(cmd, "lv:camraw", 9) == 0) {''', '''	} else if (strncmp(cmd, "lv:cpp ", 7) == 0) {
		extern void lv_cpp_cmd(const char *a);          /* lavender (mk_cppdiag.py): DIAG */
		lv_cpp_cmd(cmd + 7);
	} else if (strncmp(cmd, "lv:camraw", 9) == 0) {''')
print("ok")
