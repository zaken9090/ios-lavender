"""lavender: the camera post processor (CPP) - power, firmware, messages.

The CPP filters, scales and crops a 4:2:0 picture in memory. A microcontroller runs it: its firmware comes from the
phone's own vendor partition (firmware/cpp_firmware_v1_12_*), is pushed through a FIFO and started, then takes one message a
frame and answers each. Here: cp_on (clock, power domain, SMMU stream, firmware), cp_message (a message and its answer,
polled), cp_off (before the camera's power domain goes). Used while the camera streams, one caller at a time (cp_lock).

usage: python mk_cpp.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


C = f'{tree}/bsd/dev/sweet_cam.c'

patch(C, '''extern void lv_usb_shot_raw(''', '''#include <libkern/crc.h>                /* lavender (mk_cpp.py) */
extern void lv_usb_shot_raw(''')

# files of other directories of the vendor partition
patch(C, '''/* /lib/NAME of the vendor partition into a new buffer; NULL if not there */
static uint8_t *
ce_file(const char *name, uint64_t *out_size)
{''', '''/* lavender (mk_cpp.py): the directory's last name (by strcmp) that starts with prefix, into best; how many there are */
static unsigned
ce_prefix(struct cam_e4 *f, uint32_t dino, const char *prefix, char *best, size_t nbest, uint8_t *b, uint8_t *tmp)
{
	uint8_t iblk[60];
	uint64_t size;
	uint32_t flags;
	const size_t len = strlen(prefix);
	unsigned n = 0;

	best[0] = 0;
	if (!ce_inode(f, dino, iblk, &size, &flags)) {
		return 0;
	}
	for (uint32_t lb = 0; lb < 8192 && (uint64_t)lb * f->bs < size; lb++) {
		uint64_t pb = ce_map(f, iblk, flags, lb, tmp);
		if (pb == 0 || !ce_rd(pb * f->bs, b, f->bs)) {
			continue;
		}
		for (uint32_t o = 0; o + 8 <= f->bs;) {
			uint16_t rl = le16(b + o + 4);
			uint8_t nl = b[o + 6];
			if (rl < 8 || o + rl > f->bs) {
				break;
			}
			if (le32(b + o) != 0 && nl >= len && nl < nbest && o + 8 + nl <= f->bs && memcmp(b + o + 8, prefix, len) == 0) {
				char name[64];
				memcpy(name, b + o + 8, MIN(nl, sizeof(name) - 1));
				name[MIN(nl, sizeof(name) - 1)] = 0;
				printf("LV CAM: vendor: %s\\n", name);
				n++;
				if (strcmp(name, best) > 0) {
					strlcpy(best, name, nbest);
				}
			}
			o += rl;
		}
	}
	return n;
}

/* /lib/NAME of the vendor partition into a new buffer; NULL if not there */
static uint8_t *ce_file_in(const char *dir, const char *name, bool prefix, uint64_t *out_size);
static uint8_t *
ce_file(const char *name, uint64_t *out_size)
{
	return ce_file_in("lib", name, false, out_size);
}

/* (mk_cpp.py) /DIR/NAME; prefix: the last of the names that start with NAME */
static uint8_t *
ce_file_in(const char *dir, const char *name, bool prefix, uint64_t *out_size)
{''')
patch(C, '''	ino = ce_lookup(&f, 2, "lib", b, tmp);
	ino = ino ? ce_lookup(&f, ino, name, b, tmp) : 0;''', '''	ino = ce_lookup(&f, 2, dir, b, tmp);
	char found[64];
	if (prefix && ino != 0) {               /* (mk_cpp.py) */
		name = ce_prefix(&f, ino, name, found, sizeof(found), b, tmp) != 0 ? found : name;
	}
	ino = ino ? ce_lookup(&f, ino, name, b, tmp) : 0;''')

patch(C, '''/*
 * lavender (mk_jpeghw.py): the JPEG encoder block. One encode at a time''', r'''/*
 * lavender (mk_cpp.py): the camera post processor. cp_lock held around all of it.
 */
#define CP_PA           0x0ca04000u             /* the microcontroller's interface */
#define CP_HW_PA        0x0ca18000u             /* the core */
#define CP_VBIF_PA      0x0ca80000u
#define CP_CMD          0x3e646d63u             /* the first word of a message, either way; also the boot loader's prompt */
#define CP_TRAILER      0xabcdefaau
#define CP_SID          0xa00u
static vm_offset_t cp_mc, cp_hw, cp_vb;
static uint8_t *cp_fw;
static uint64_t cp_fw_size;
static bool cp_up, cp_bad;
static volatile uint32_t cp_lock;

static void
cp_take(void)
{
	while (!OSCompareAndSwap(0, 1, &cp_lock)) {
		IOSleep(1);
	}
}

static void
cp_give(void)
{
	OSMemoryBarrier();
	cp_lock = 0;
}

static bool
cp_smmu(void)
{
	static bool done;
	if (done) {
		return true;
	}
	if (cr_smmu == 0 || (rd(cam_mmcc, 0xe020) & 0x80000000u) == 0) {
		return false;
	}
	uint32_t nsmr = smmu_rd(0x20) & 0xff, cb = ~0u;
	for (uint32_t i = 0; i < nsmr && i < 128; i++) {
		uint32_t smr = smmu_rd(0x800 + 4 * i);
		if (smr_hit(smr, CP_SID)) {
			done = true;
			return true;
		}
		if (smr_hit(smr, 0x400)) {
			cb = smmu_rd(0xc00 + 4 * i);
		}
	}
	if (cb == ~0u || ((cb >> 16) & 3) != 0) {
		printf("LV CPP: no Venus context bank (S2CR 0x%08x)\n", cb);
		return false;
	}
	for (uint32_t i = 1; i < nsmr && i < 128; i++) {
		if ((smmu_rd(0x800 + 4 * i) >> 31) == 0) {
			uint32_t val = (1u << 31) | CP_SID;
			smmu_wr(0xc00 + 4 * i, cb & 0xff);
			smmu_wr(0x800 + 4 * i, val);
			uint32_t back = smmu_rd(0x800 + 4 * i);
			printf("LV CPP: SMR%u = 0x%08x (wrote 0x%08x) -> CB%u\n", i, back, val, cb & 0xff);
			done = back == val;
			return done;
		}
	}
	printf("LV CPP: no free SMR\n");
	return false;
}

static const struct { uint32_t off; const char *name; } cp_br[5] = {
	{ 0x3494, "micro_ahb" }, { 0x36b4, "cpp_ahb" }, { 0x36c8, "cpp_vbif_ahb" }, { 0x36c4, "cpp_axi" }, { 0x36b0, "cpp" },
};

static void
cp_power_off(void)
{
	for (unsigned i = 5; i-- > 0;) {
		(void)cam_branch(cp_br[i].off, false, cp_br[i].name);
	}
	wr(cam_mmcc, 0x36d4, rd(cam_mmcc, 0x36d4) | 1);
	(void)cam_rcg(0x3640, 0, "cpp");
}

/* the FIFO to the microcontroller empty */
static bool
cp_rx_empty(void)
{
	for (int i = 0; i < 4000; i++) {
		if ((rd(cp_mc, 0x1c) & 2) == 0) {
			return true;
		}
		delay(5);
	}
	return false;
}

/* a word from it within ms */
static bool
cp_word(uint32_t *v, uint32_t ms)
{
	uint64_t t0 = mach_absolute_time(), ns = 0;
	for (unsigned i = 0; ns < ms * 1000000ull; i++) {
		if (rd(cp_mc, 0x14) & 2) {
			*v = rd(cp_mc, 0x10);
			return true;
		}
		if (i < 20) {
			delay(10);
		} else {
			IOSleep(1);
		}
		absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	}
	return false;
}

static bool
cp_expect(uint32_t want, const char *what)
{
	uint32_t v = 0;
	if (cp_word(&v, 50) && v == want) {
		return true;
	}
	printf("LV CPP: %s: 0x%08x instead of 0x%08x\n", what, v, want);
	return false;
}

static bool
cp_push(const uint32_t *w, uint32_t n)
{
	for (uint32_t i = 0; i < n; i++) {
		if ((i & 511) == 0 && !cp_rx_empty()) {
			return false;
		}
		wr(cp_mc, 0x18, w[i]);
	}
	return true;
}

static bool
cp_boot(void)
{
	const uint32_t load[3] = { 2, (uint32_t)cp_fw_size, 0 }, jump[2] = { 3, 0x20 };
	wr(cp_vb, 0x004, 1);
	wr(cp_mc, 0x030, 1);
	wr(cp_mc, 0x020, 1);
	if (!cp_expect(CP_CMD, "the boot loader")) {
		return false;
	}
	wr(cp_mc, 0x008, 0xffffffffu);
	if (!cp_push(load, 3) || !cp_rx_empty() || !cp_push((const uint32_t *)(const void *)cp_fw, (uint32_t)cp_fw_size / 4)) {
		printf("LV CPP: the firmware is not taken\n");
		return false;
	}
	wr(cp_hw, 0x00c, 0);
	if (!cp_expect(0x0a0a4b4f, "the firmware's check") || !cp_expect(CP_CMD, "the prompt after it") || !cp_rx_empty() ||
	    !cp_push(jump, 2) || !cp_expect(CP_CMD, "the start") || !cp_expect(1, "the start's length") ||
	    !cp_expect(1, "the start's answer") || !cp_expect(CP_TRAILER, "the start's end")) {
		return false;
	}
	wr(cp_mc, 0x00c, 0x7c8);
	wr(cp_mc, 0x008, 0xffff);
	for (uint32_t o = 0x550; o <= 0x58c; o += 4) {
		wr(cp_vb, o, 0x55555555);
	}
	return true;
}

/* powered and the firmware running (cp_lock held, the camera streaming) */
static bool
cp_on(void)
{
	if (cp_up) {
		return true;
	}
	if (cp_bad || cam_mmcc == 0 || !cam_live_up || (rd(cam_mmcc, CAMSS_GDSC) & 0x80000000u) == 0 || !cp_smmu()) {
		return false;
	}
	if (cp_mc == 0) {
		cp_mc = ml_io_map(CP_PA, 0x1000);
		cp_hw = ml_io_map(CP_HW_PA, 0x3000);
		cp_vb = ml_io_map(CP_VBIF_PA, 0x3000);
	}
	if (cp_fw == NULL) {
		/* version 1.12 is this core's (0x60010002); the partition has a dozen, for other ones */
		char name[48] = "cpp_firmware_v1_12_";
		(void)PE_parse_boot_argn("lv_cpp_fw", name, sizeof(name));
		cp_fw = ce_file_in("firmware", name, true, &cp_fw_size);
		printf("LV CPP: firmware: %llu bytes, CRC 0x%08x\n", cp_fw_size, cp_fw != NULL ? crc32(0, cp_fw, (size_t)cp_fw_size) : 0);
		if (cp_fw == NULL || cp_fw_size < 1024 || cp_fw_size > 65536 || (cp_fw_size & 3) != 0) {
			cp_bad = true;
			return false;
		}
	}
	uint64_t t0 = mach_absolute_time(), ns;
	uint32_t clk = 0x504;                           /* GPLL0 / 2.5: 240 MHz */
	(void)PE_parse_boot_argn("lv_cpp_clk", &clk, sizeof(clk));
	bool ok = cam_rcg(0x3640, clk, "cpp");
	wr(cam_mmcc, 0x36d4, rd(cam_mmcc, 0x36d4) & ~1u);
	for (int i = 0; i < 500 && !(rd(cam_mmcc, 0x36d4) & (1u << 31)); i++) {
		delay(20);
	}
	if (!(rd(cam_mmcc, 0x36d4) & (1u << 31))) {
		printf("LV CPP: the power domain does not come up (0x%08x)\n", rd(cam_mmcc, 0x36d4));
		ok = false;
	}
	wr(cam_mmcc, 0x3490, 1);                        /* the microcontroller's reset */
	delay(20);
	wr(cam_mmcc, 0x3490, 0);
	delay(20);
	for (unsigned i = 0; i < 5 && ok; i++) {
		ok = cam_branch(cp_br[i].off, true, cp_br[i].name);
	}
	if (ok) {
		printf("LV CPP: version 0x%08x caps 0x%08x\n", rd(cp_hw, 0), rd(cp_hw, 4));
		ok = cp_boot();
	}
	absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	printf("LV CPP: %s in %llu us\n", ok ? "firmware running" : "NOT started", ns / 1000);
	if (!ok) {
		cp_power_off();
		cp_bad = true;                          /* not again this boot */
		return false;
	}
	cp_up = true;
	return true;
}

static void
cp_off(void)
{
	if (!cp_up) {
		return;
	}
	wr(cp_mc, 0x00c, 0);
	wr(cp_hw, 0x00c, 0);
	wr(cp_hw, 0x014, 0xfffff);
	wr(cp_hw, 0x16c, 1);                            /* its bus transfers stop */
	delay(1000);
	wr(cp_hw, 0x008, 0x3df77);
	delay(1000);
	wr(cp_mc, 0x030, 0);
	cp_power_off();
	cp_up = false;
	printf("LV CPP: off\n");
}

/* a message (id: its command, w: from CP_CMD to the trailer) and its answer; the answer's third word, -1: none */
static int
cp_message(uint32_t id, const uint32_t *w, uint32_t n, uint32_t ms)
{
	uint32_t v = 0, len = 0, st = 0;
	wr(cp_mc, 0x008, 0xffffffffu);
	if (!cp_rx_empty()) {
		return -1;
	}
	wr(cp_mc, 0x18, id);
	for (uint32_t i = 0; i < n; i++) {
		if (i != 0 && (i & 511) == 511 && !cp_rx_empty()) {
			return -1;
		}
		wr(cp_mc, 0x18, w[i]);
	}
	if (!cp_word(&v, ms) || v != CP_CMD || !cp_word(&len, 5) || len == 0 || len > 16) {
		printf("LV CPP: no answer (0x%08x %u; IRQ 0x%08x, core 0x%08x)\n", v, len, rd(cp_mc, 0x004), rd(cp_hw, 0x010));
		return -1;
	}
	for (uint32_t i = 0; i < len; i++) {
		if (!cp_word(&v, 5)) {
			return -1;
		}
		st = i == 0 ? v : st;
	}
	if (!cp_word(&v, 5) || v != CP_TRAILER) {
		printf("LV CPP: the answer does not end (0x%08x)\n", v);
		return -1;
	}
	return (int)st;
}

/*
 * lavender (mk_jpeghw.py): the JPEG encoder block. One encode at a time''')

patch(C, '''static volatile uint32_t cj_busy; ''', '''static void cp_take(void);
static void cp_give(void);
static void cp_off(void);                /* lavender (mk_cpp.py) */
static volatile uint32_t cj_busy; ''')
patch(C, '''	/* everything back */
	for (unsigned i = CAM_FIRST_RESET;''', '''	cp_take();                              /* lavender (mk_cpp.py): the post processor goes first */
	cp_off();
	cp_give();
	/* everything back */
	for (unsigned i = CAM_FIRST_RESET;''')
print("ok")
