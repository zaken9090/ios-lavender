r"""lavender: cameras, stage 2a - the main sensor streams (patch 1391).

DIAG `lv:camraw [MODE]` powers the camera modules as lv:camid does, gives the main module (S5KGM1, CCI bus 1,
address 0x10) its 24 MHz master clock and programs it the way the stock camera stack does, starts it, watches
its frame counter for a second, stops it and powers everything down again.

Nothing of the vendor's is in the repo: the register tables are read at run time from the phone's own vendor
partition - /lib/libmmcamera_lavender_s5kgm1_*.so (a small read-only ext4 reader, extent trees of any depth)
- and taken from the library's sensor description in its .data section (32-bit ELF):
  +0x0008  name ("lavender_s5kgm1_...")
  +0x62ac  start settings, +0x65dc stop settings   (100 entries of {u16 reg, u16 value, u32 delay}, then
                                                    u16 size, u32 address type, u32 data type, u32 delay)
  +0x9f70  init settings, +0x5c0d4 + 24016 * MODE  resolution MODE   (3000 entries, then the same tail)
A table ends at its first all-zero entry. All three s5kgm1 module variants carry the same tables.
Delays above 100 are microseconds (the reset entry), else milliseconds.

Master clock 24 MHz = MMPLL10 (576 MHz, L 0x1e, config 0x4289, as Linux's mmcc-sdm660.c) / 24 through mclk3's
RCG (src 3, M/N 1/24, dual edge). lv_cam_mclk=19 keeps the 19.2 MHz crystal (the sensor then runs 20 % slow).
MODE defaults to 2 (2000x1500, 30 fps). Lines "LV CAM: ...".

usage: python mk_camraw1.py XNU_TREE   (after mk_isp7.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch(f'{tree}/bsd/dev/sweet_usb.c', [(
    r'''	} else if (strcmp(cmd, "lv:camid") == 0) {''',
    r'''	} else if (strncmp(cmd, "lv:camraw", 9) == 0) {
		extern void lv_cam_raw(const char *arg);        /* lavender (mk_camraw1.py): bsd/dev/sweet_cam.c */
		lv_cam_raw(cmd + 9);
	} else if (strcmp(cmd, "lv:camid") == 0) {''')])

patch(f'{tree}/bsd/dev/sweet_cam.c', [
    (r'''#include <libkern/OSAtomic.h>
''', r'''#include <libkern/OSAtomic.h>
#include <kern/kalloc.h>
'''),
    (r'''void lv_cam_id(void);
''', r'''void lv_cam_id(void);
void lv_cam_raw(const char *arg);
extern int sweet_ufs_read_part(const char *want, uint64_t off, void *dst, uint64_t len);
'''),
    (r'''static void
cam_thread(void *arg __unused, wait_result_t w __unused)
{''', r'''/* ---------------- lv:camraw (mk_camraw1.py): the main sensor's tables from the vendor partition */
static unsigned cam_mode;               /* 0 lv:camid; 1 lv:camraw */
static unsigned cam_res = 2, cam_mclk = 24;

struct cam_e4 {
	uint32_t bs, ipg, isz, dsz;
	uint64_t gdt;
};

static bool
ce_rd(uint64_t off, void *dst, uint64_t len)
{
	return sweet_ufs_read_part("vendor", off, dst, len) == 0;
}

static inline uint32_t
le32(const uint8_t *p)
{
	return p[0] | (p[1] << 8) | (p[2] << 16) | ((uint32_t)p[3] << 24);
}

static inline uint16_t
le16(const uint8_t *p)
{
	return (uint16_t)(p[0] | (p[1] << 8));
}

/* the 60 bytes of i_block, size and flags of inode ino */
static bool
ce_inode(struct cam_e4 *f, uint32_t ino, uint8_t *iblk, uint64_t *size, uint32_t *flags)
{
	uint8_t gd[64], in[128];
	uint32_t g = (ino - 1) / f->ipg, idx = (ino - 1) % f->ipg;

	if (!ce_rd(f->gdt + (uint64_t)g * f->dsz, gd, f->dsz > 64 ? 64 : f->dsz)) {
		return false;
	}
	uint64_t itab = le32(gd + 8);
	if (f->dsz >= 64) {
		itab |= (uint64_t)le32(gd + 0x28) << 32;
	}
	if (!ce_rd(itab * f->bs + (uint64_t)idx * f->isz, in, sizeof(in))) {
		return false;
	}
	*size = le32(in + 4) | ((uint64_t)le32(in + 108) << 32);
	*flags = le32(in + 32);
	memcpy(iblk, in + 40, 60);
	return true;
}

/* physical block of logical block lb (0: a hole or not understood); tmp: one block of scratch */
static uint64_t
ce_map(struct cam_e4 *f, const uint8_t *iblk, uint32_t flags, uint32_t lb, uint8_t *tmp)
{
	const uint8_t *h = iblk;
	unsigned room = 4;

	if (!(flags & 0x80000)) {
		return lb < 12 ? le32(iblk + 4 * lb) : 0;
	}
	for (int level = 0; level < 6; level++) {
		uint16_t n = le16(h + 2), depth = le16(h + 6);
		if (le16(h) != 0xF30A || n > room) {
			return 0;
		}
		if (depth == 0) {
			for (uint16_t i = 0; i < n; i++) {
				const uint8_t *e = h + 12 + 12 * i;
				uint32_t first = le32(e), cnt = le16(e + 4);
				if (cnt > 32768) {
					return 0;               /* (not written yet) */
				}
				if (lb >= first && lb < first + cnt) {
					return (((uint64_t)le16(e + 6) << 32) | le32(e + 8)) + (lb - first);
				}
			}
			return 0;
		}
		const uint8_t *pick = NULL;
		for (uint16_t i = 0; i < n; i++) {
			if (le32(h + 12 + 12 * i) <= lb) {
				pick = h + 12 + 12 * i;
			}
		}
		if (pick == NULL) {
			return 0;
		}
		uint64_t child = le32(pick + 4) | ((uint64_t)le16(pick + 8) << 32);
		if (!ce_rd(child * f->bs, tmp, f->bs)) {
			return 0;
		}
		h = tmp;
		room = (f->bs - 12) / 12;
	}
	return 0;
}

/* inode of name in directory dino, 0 if absent */
static uint32_t
ce_lookup(struct cam_e4 *f, uint32_t dino, const char *name, uint8_t *b, uint8_t *tmp)
{
	uint8_t iblk[60];
	uint64_t size;
	uint32_t flags;
	size_t len = strlen(name);

	if (!ce_inode(f, dino, iblk, &size, &flags)) {
		return 0;
	}
	for (uint32_t lb = 0; lb < 8192 && (uint64_t)lb * f->bs < size; lb++) {
		uint64_t pb = ce_map(f, iblk, flags, lb, tmp);
		if (pb == 0 || !ce_rd(pb * f->bs, b, f->bs)) {
			continue;
		}
		for (uint32_t o = 0; o + 8 <= f->bs;) {
			uint32_t ino = le32(b + o);
			uint16_t rl = le16(b + o + 4);
			uint8_t nl = b[o + 6];
			if (rl < 8 || o + rl > f->bs) {
				break;
			}
			if (ino != 0 && nl == len && o + 8 + nl <= f->bs && memcmp(b + o + 8, name, len) == 0) {
				return ino;
			}
			o += rl;
		}
	}
	return 0;
}

/* /lib/NAME of the vendor partition into a new buffer; NULL if not there */
static uint8_t *
ce_file(const char *name, uint64_t *out_size)
{
	struct cam_e4 f = { 0, 0, 0, 32, 0 };
	uint8_t sb[256], iblk[60];
	uint8_t *b = NULL, *tmp = NULL, *data = NULL;
	uint64_t size = 0;
	uint32_t flags, ino;

	if (!ce_rd(1024, sb, sizeof(sb)) || le16(sb + 56) != 0xEF53) {
		printf("LV CAM: the vendor partition is not ext4 (or unreadable)\n");
		return NULL;
	}
	f.bs = 1024u << le32(sb + 24);
	f.ipg = le32(sb + 40);
	f.isz = le16(sb + 88);
	if (le32(sb + 96) & 0x80) {
		f.dsz = le16(sb + 254);
	}
	if (f.dsz < 32) {
		f.dsz = 32;
	}
	f.gdt = (uint64_t)(f.bs == 1024 ? 2 : 1) * f.bs;
	if (f.bs > 65536 || f.ipg == 0 || f.isz < 128) {
		printf("LV CAM: vendor superblock not understood\n");
		return NULL;
	}
	b = kalloc_data(f.bs, Z_WAITOK);
	tmp = kalloc_data(f.bs, Z_WAITOK);
	if (b == NULL || tmp == NULL) {
		goto out;
	}
	ino = ce_lookup(&f, 2, "lib", b, tmp);
	ino = ino ? ce_lookup(&f, ino, name, b, tmp) : 0;
	if (ino == 0 || !ce_inode(&f, ino, iblk, &size, &flags) || size == 0 || size > (8u << 20)) {
		size = 0;
		goto out;
	}
	data = kalloc_data((vm_size_t)size, Z_WAITOK | Z_ZERO);
	for (uint32_t lb = 0; data != NULL && (uint64_t)lb * f.bs < size;) {
		uint64_t pb = ce_map(&f, iblk, flags, lb, tmp);
		uint32_t run = 1;
		while (pb != 0 && (uint64_t)(lb + run) * f.bs < size && run < 64 && ce_map(&f, iblk, flags, lb + run, tmp) == pb + run) {
			run++;
		}
		uint64_t at = (uint64_t)lb * f.bs, len = MIN((uint64_t)run * f.bs, size - at);
		if (pb != 0 && !ce_rd(pb * f.bs, data + at, len)) {
			kfree_data(data, (vm_size_t)size);
			data = NULL;
		}
		lb += run;
	}
out:
	if (b != NULL) {
		kfree_data(b, f.bs);
	}
	if (tmp != NULL) {
		kfree_data(tmp, f.bs);
	}
	*out_size = data != NULL ? size : 0;
	return data;
}

struct cam_table {
	const uint8_t *e;               /* {u16 reg, u16 value, u32 delay} */
	unsigned n, data_type;
};
static uint8_t *cam_lib;
static uint64_t cam_lib_size;
static struct cam_table cam_init, cam_mode_tab, cam_start, cam_stop;

static bool
cam_table_at(const uint8_t *d, uint32_t dsize, uint32_t off, unsigned max, struct cam_table *t)
{
	if ((uint64_t)off + 8u * max + 16 > dsize) {
		return false;
	}
	t->e = d + off;
	for (t->n = 0; t->n < max && (le32(t->e + 8 * t->n) | le32(t->e + 8 * t->n + 4)) != 0; t->n++) {
	}
	t->data_type = le32(d + off + 8 * max + 8);
	return le32(d + off + 8 * max + 4) == 2 && (t->data_type == 1 || t->data_type == 2);     /* 16-bit registers */
}

static bool
cam_lib_load(void)
{
	static const char *names[] = { "libmmcamera_lavender_s5kgm1_ofilm_i.so", "libmmcamera_lavender_s5kgm1_sunny_ii.so",
		                       "libmmcamera_lavender_s5kgm1_ofilm_iii.so" };
	const uint8_t *d = NULL;
	uint32_t dsize = 0;

	for (unsigned i = 0; cam_lib == NULL && i < 3; i++) {
		cam_lib = ce_file(names[i], &cam_lib_size);
		if (cam_lib != NULL) {
			printf("LV CAM: %s from the vendor partition, %llu bytes\n", names[i], cam_lib_size);
		}
	}
	if (cam_lib == NULL) {
		printf("LV CAM: no s5kgm1 library in the vendor partition's /lib\n");
		return false;
	}
	/* ELF32 section headers: .data */
	if (cam_lib_size < 0x34 || le32(cam_lib) != 0x464c457f || cam_lib[4] != 1) {
		goto bad;
	}
	uint32_t shoff = le32(cam_lib + 0x20), shent = le16(cam_lib + 0x2e), shnum = le16(cam_lib + 0x30), shstr = le16(cam_lib + 0x32);
	if (shent < 40 || shstr >= shnum || (uint64_t)shoff + (uint64_t)shent * shnum > cam_lib_size) {
		goto bad;
	}
	uint32_t stroff = le32(cam_lib + shoff + shent * shstr + 0x10);
	for (uint32_t i = 0; i < shnum && d == NULL; i++) {
		const uint8_t *sh = cam_lib + shoff + shent * i;
		uint32_t nm = stroff + le32(sh), off = le32(sh + 0x10), sz = le32(sh + 0x14);
		if ((uint64_t)nm + 6 <= cam_lib_size && memcmp(cam_lib + nm, ".data", 6) == 0 && (uint64_t)off + sz <= cam_lib_size) {
			d = cam_lib + off;
			dsize = sz;
		}
	}
	if (d == NULL || dsize < 0xb0000 || strncmp((const char *)d + 8, "lavender_s5kgm1", 15) != 0) {
		goto bad;
	}
	if (cam_res > 5 || !cam_table_at(d, dsize, 0x9f70, 3000, &cam_init) ||
	    !cam_table_at(d, dsize, 0x5c0d4 + 24016 * cam_res, 3000, &cam_mode_tab) ||
	    !cam_table_at(d, dsize, 0x62ac, 100, &cam_start) || !cam_table_at(d, dsize, 0x65dc, 100, &cam_stop) ||
	    cam_init.n < 50 || cam_mode_tab.n < 50 || cam_start.n == 0 || cam_stop.n == 0) {
		goto bad;
	}
	{
		const uint8_t *o = d + 0xae238 + 0x60 * cam_res;      /* out info: width, height, line length, frame length */
		printf("LV CAM: %.32s: init %u, mode %u %u (%ux%u, line %u, frame %u lines), start %u, stop %u entries\n", d + 8,
		    cam_init.n, cam_res, cam_mode_tab.n, le16(o), le16(o + 2), le16(o + 4), le16(o + 6), cam_start.n, cam_stop.n);
	}
	return true;
bad:
	printf("LV CAM: the library's layout is not the one known\n");
	kfree_data(cam_lib, (vm_size_t)cam_lib_size);
	cam_lib = NULL;
	return false;
}

static int
cam_write_table(const struct cam_table *t, const char *what)
{
	unsigned bad = 0;

	for (unsigned i = 0; i < t->n; i++) {
		const uint8_t *e = t->e + 8 * i;
		uint16_t reg = le16(e), val = le16(e + 2);
		uint32_t dl = le32(e + 4);
		uint8_t b[4] = { (uint8_t)(reg >> 8), (uint8_t)reg, (uint8_t)(val >> 8), (uint8_t)val };
		int r = t->data_type == 2 ? cci_write(1, 0x10, b, 4) : (b[2] = (uint8_t)val, cci_write(1, 0x10, b, 3));
		if (r != 0 && bad++ < 4) {
			printf("LV CAM: %s entry %u (%04x = %04x): error %d\n", what, i, reg, val, r);
		}
		if (dl > 100) {
			delay(dl);              /* microseconds */
		} else if (dl != 0) {
			IOSleep(dl);
		}
	}
	return (int)bad;
}

static void
cam_raw_run(void)
{
	uint32_t id = 0, fc[12], ms = 0;
	int bad;

	if (cam_reg(1, 0x10, 0x0000, 2, 2, &id) != 0 || id != 0x08d1) {
		printf("LV CAM: the main sensor does not answer as S5KGM1 (id %04x)\n", id);
		return;
	}
	uint64_t t0 = mach_absolute_time();
	bad = cam_write_table(&cam_init, "init") + cam_write_table(&cam_mode_tab, "mode");
	uint64_t t1 = mach_absolute_time(), ns = 0;
	absolutetime_to_nanoseconds(t1 - t0, &ns);
	printf("LV CAM: init + mode written in %llu ms, %d errors\n", ns / 1000000, bad);
	(void)cam_reg(1, 0x10, 0x0005, 2, 1, &fc[0]);
	bad += cam_write_table(&cam_start, "start");
	for (unsigned i = 0; i < 12; i++) {
		uint32_t mode = 0xff;
		fc[i] = 0xffff;
		(void)cam_reg(1, 0x10, 0x0005, 2, 1, &fc[i]);
		(void)cam_reg(1, 0x10, 0x0100, 2, 1, &mode);
		if (i == 0 || i == 11) {
			printf("LV CAM: %u ms after start: frame count %u, mode select %u\n", ms, fc[i], mode);
		}
		IOSleep(100);
		ms += 100;
	}
	printf("LV CAM: frame counts every 100 ms: %u %u %u %u %u %u %u %u %u %u %u %u -> %s\n", fc[0], fc[1], fc[2], fc[3], fc[4],
	    fc[5], fc[6], fc[7], fc[8], fc[9], fc[10], fc[11], fc[11] != fc[0] && fc[11] != 0xffff ? "STREAMING" : "not streaming");
	(void)cam_write_table(&cam_stop, "stop");
}

/* mclk3 at 24 MHz: MMPLL10 at 576 MHz, divided by 24 */
#define MMPLL10         0x190
static uint32_t cam_pll_was = ~0u;

static bool
cam_mclk_24(uint32_t rcg)
{
	cam_pll_was = rd(cam_mmcc, MMPLL10);
	if ((cam_pll_was & 0x80000007u) != 0x80000007u) {
		wr(cam_mmcc, MMPLL10, 0);
		wr(cam_mmcc, MMPLL10 + 0x04, 0x1e);
		wr(cam_mmcc, MMPLL10 + 0x08, 0);
		wr(cam_mmcc, MMPLL10 + 0x0c, 0);
		wr(cam_mmcc, MMPLL10 + 0x18, 0x4289);
		wr(cam_mmcc, MMPLL10 + 0x10, rd(cam_mmcc, MMPLL10 + 0x10) | 1);
		wr(cam_mmcc, MMPLL10, 2);               /* bypass off */
		delay(5);
		wr(cam_mmcc, MMPLL10, 6);               /* out of reset */
		int i;
		for (i = 0; i < 1000 && !(rd(cam_mmcc, MMPLL10) & (1u << 31)); i++) {
			delay(5);
		}
		if (i == 1000) {
			printf("LV CAM: MMPLL10 does not lock (0x%08x); mclk from the crystal\n", rd(cam_mmcc, MMPLL10));
			wr(cam_mmcc, MMPLL10, 0);
			cam_pll_was = ~0u;
			return cam_rcg(rcg, 0, "mclk");
		}
		wr(cam_mmcc, MMPLL10, 7);
	}
	wr(cam_mmcc, rcg + 0x08, 0x01);                 /* M */
	wr(cam_mmcc, rcg + 0x0c, 0xe8);                 /* N: ~(24 - 1) */
	wr(cam_mmcc, rcg + 0x10, 0xe7);                 /* D: ~24 */
	printf("LV CAM: MMPLL10 %s (mode 0x%08x), mclk3 24 MHz\n", (cam_pll_was & 1) ? "was on" : "started", rd(cam_mmcc, MMPLL10));
	return cam_rcg(rcg, 0x2301, "mclk3");
}

static void
cam_pll_back(void)
{
	if (cam_pll_was != ~0u && !(cam_pll_was & 1)) {
		wr(cam_mmcc, MMPLL10, cam_pll_was & ~7u);
	}
	cam_pll_was = ~0u;
}

static void
cam_thread(void *arg __unused, wait_result_t w __unused)
{'''),
    (r'''	if (cam_mmcc == 0) {
		cam_gcc_cfg = ml_io_map(GCC_PA + 0x9000, 0x1000);''', r'''	if (cam_mode && cam_lib == NULL && !cam_lib_load()) {
		cam_busy = 0;
		return;
	}
	if (cam_mmcc == 0) {
		cam_gcc_cfg = ml_io_map(GCC_PA + 0x9000, 0x1000);'''),
    (r'''			ok = cam_rcg(mclk_rcg[i], 0, "mclk") && cam_branch(mclk_br[i], true, "mclk") && ok;     /* the crystal, 19.2 MHz */''',
     r'''			ok = (i == 2 && cam_mode && cam_mclk == 24 ? cam_mclk_24(mclk_rcg[i]) : cam_rcg(mclk_rcg[i], 0, "mclk")) &&
			    cam_branch(mclk_br[i], true, "mclk") && ok;     /* the crystal, 19.2 MHz (mclk3 24 MHz for lv:camraw) */'''),
    (r'''		printf("LV CAM: CCI version 0x%08x; scanning\n", rd(cam_cci, CCI_HW_VERSION));
		cam_scan(0);
		cam_scan(1);''', r'''		if (cam_mode) {
			cam_raw_run();
		} else {
			printf("LV CAM: CCI version 0x%08x; scanning\n", rd(cam_cci, CCI_HW_VERSION));
			cam_scan(0);
			cam_scan(1);
		}'''),
    (r'''		(void)cam_branch(mclk_br[i], false, "mclk");
	}''', r'''		(void)cam_branch(mclk_br[i], false, "mclk");
	}
	for (unsigned i = 0; i < 3; i++) {
		(void)cam_rcg(mclk_rcg[i], 0, "mclk");          /* (back to the crystal) */
	}
	cam_pll_back();'''),
    (r'''	printf("LV USB: DIAG lv:camid: the camera modules are powered for a moment and asked who they are (mk_camid.py)\n");''',
     r'''	cam_mode = 0;
	printf("LV USB: DIAG lv:camid: the camera modules are powered for a moment and asked who they are (mk_camid.py)\n");'''),
    (r'''#endif /* ARM64_BOARD_CONFIG_SWEET */''', r'''void
lv_cam_raw(const char *arg)
{
	thread_t thread;

	if (!OSCompareAndSwap(0, 1, &cam_busy)) {
		printf("LV CAM: still running\n");
		return;
	}
	while (*arg == ' ') {
		arg++;
	}
	if (*arg >= '0' && *arg <= '5' && cam_res != (unsigned)(*arg - '0')) {
		cam_res = (unsigned)(*arg - '0');
		if (cam_lib != NULL) {
			kfree_data(cam_lib, (vm_size_t)cam_lib_size);
			cam_lib = NULL;                 /* (the tables again, for the other mode) */
		}
	}
	(void)PE_parse_boot_argn("lv_cam_mclk", &cam_mclk, sizeof(cam_mclk));
	cam_mode = 1;
	printf("LV USB: DIAG lv:camraw: the main camera streams for a second, mode %u, mclk %u MHz (mk_camraw1.py)\n", cam_res, cam_mclk);
	if (kernel_thread_start(cam_thread, NULL, &thread) == KERN_SUCCESS) {
		thread_set_thread_name(thread, "lv_cam");
		thread_deallocate(thread);
	} else {
		cam_busy = 0;
	}
}
#endif /* ARM64_BOARD_CONFIG_SWEET */'''),
])
print('mk_camraw1: ok')
