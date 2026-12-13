r"""lavender DIAG: why the camera's RDI path writes nothing after its first session (patch 1423, to be reverted).

Every second live session of a boot (photo -> video, camera reopened) got start-of-frame interrupts but its
write master only overflowed: 0 bytes written, "bus NOT halted" at stop. This logs the multimedia SMMU (global
fault status, the camera's context bank), the camera VBIF and the VFE bus at each RDI start and stop, and with
all non-zero VFE, CSID, ISPIF, VBIF and camera clock registers 1.5 s into sessions 1 and 2 ("LV CAM: dump"); with
lv_cam_rtry=1 it tries one change per session (session 2 + n: variant n % 4):
  0 nothing; 1 at start: the bank's fault status cleared and a stalled transaction terminated;
  2 at stop: the VFE left powered and clocked; 3 at stop: no bus halt request.

usage: python mk_camrdi_diag.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, pairs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (rel, s.count(old), old[:70])
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch('bsd/dev/sweet_cam.c', [
('''static bool
smr_hit(uint32_t smr, uint32_t sid)
{
	return (smr >> 31) != 0 && ((smr ^ sid) & ~((smr >> 16) & 0x7fff) & 0x7fff) == 0;
}
''', '''static bool
smr_hit(uint32_t smr, uint32_t sid)
{
	return (smr >> 31) != 0 && ((smr ^ sid) & ~((smr >> 16) & 0x7fff) & 0x7fff) == 0;
}

/* lavender DIAG (mk_camrdi_diag.py) */
static vm_offset_t cr_smmub;
static unsigned cr_sess, cr_variant;

static uint32_t
smmub_rd(uint32_t off)
{
	uint32_t v;
	volatile uint8_t *a = (volatile uint8_t *)(cr_smmub + off);
	__asm__ volatile ("dsb sy\\n\\tldr %w0, [%1]" : "=r"(v) : "r"(a) : "memory");
	return v;
}

static void
smmub_wr(uint32_t off, uint32_t v)
{
	volatile uint8_t *a = (volatile uint8_t *)(cr_smmub + off);
	__asm__ volatile ("dsb sy\\n\\tstr %w0, [%1]\\n\\tdsb sy" :: "r"(v), "r"(a) : "memory");
}

/* the camera's context bank offset (0: unknown) */
static uint32_t
cam_diag_cbp(void)
{
	if (cr_smmub == 0) {
		cr_smmub = ml_io_map(0x0cd00000u, 0x40000);
	}
	if (cr_smmub == 0) {
		return 0;
	}
	uint32_t id0 = smmub_rd(0x20), id1 = smmub_rd(0x24), nsmr = id0 & 0xff;
	uint32_t psize = (id1 & (1u << 31)) ? 0x10000 : 0x1000, npage = 1u << (((id1 >> 28) & 7) + 1);
	for (uint32_t i = 0; i < nsmr && i < 128; i++) {
		if (smr_hit(smmub_rd(0x800 + 4 * i), 0xc00)) {
			uint32_t cbp = npage * psize + (smmub_rd(0xc00 + 4 * i) & 0xff) * psize;
			return cbp + psize <= 0x40000 ? cbp : 0;
		}
	}
	return 0;
}

static void
cam_rdi_diag(const char *when)
{
	uint32_t cbp = cam_diag_cbp();
	printf("LV CAM: diag %s (session %u variant %u): SMMU GFSR 0x%x GFSYNR0 0x%x GFSYNR1 0x%x; bank +0x%x SCTLR 0x%x FSR 0x%x "
	    "FAR 0x%x_%08x FSYNR0 0x%x\\n", when, cr_sess, cr_variant, cr_smmub ? smmub_rd(0x48) : 0, cr_smmub ? smmub_rd(0x50) : 0,
	    cr_smmub ? smmub_rd(0x54) : 0, cbp, cbp ? smmub_rd(cbp) : 0, cbp ? smmub_rd(cbp + 0x58) : 0, cbp ? smmub_rd(cbp + 0x64) : 0,
	    cbp ? smmub_rd(cbp + 0x60) : 0, cbp ? smmub_rd(cbp + 0x68) : 0);
	char line[600];
	unsigned len = 0;
	for (uint32_t o = 0; o < 0x220 && len < sizeof(line) - 24; o += 4) {
		if (o == 0x100) {
			o = 0x200;
		}
		uint32_t v = rd(cr_vbif, o);
		if (v != 0) {
			len += (unsigned)snprintf(line + len, sizeof(line) - len, " %x=%x", o, v);
		}
	}
	printf("LV CAM: diag %s: vbif%s\\n", when, len ? line : " all 0");
	printf("LV CAM: diag %s: vfe 07c=%x 338=%x 400=%x 4ac=%x 0a4=%x 0ac=%x 0b4=%x 0b8=%x 46c=%x cec=%x 06c=%x 070=%x\\n", when,
	    rd(cr_vfe, 0x07c), rd(cr_vfe, 0x338), rd(cr_vfe, 0x400), rd(cr_vfe, 0x4ac), rd(cr_vfe, 0x0a4), rd(cr_vfe, 0x0ac),
	    rd(cr_vfe, 0x0b4), rd(cr_vfe, 0x0b8), rd(cr_vfe, 0x46c), rd(cr_vfe, 0xcec), rd(cr_vfe, 0x06c), rd(cr_vfe, 0x070));
}

/* every non-zero register of a block, 12 a line */
static void
cam_rdi_dump1(const char *name, vm_offset_t b, uint32_t from, uint32_t to)
{
	char line[300];
	unsigned len = 0, n = 0;
	for (uint32_t o = from; o < to; o += 4) {
		uint32_t v = rd(b, o);
		if (v == 0) {
			continue;
		}
		len += (unsigned)snprintf(line + len, sizeof(line) - len, " %x=%x", o, v);
		if (++n % 12 == 0) {
			printf("LV CAM: dump s%u %s:%s\\n", cr_sess, name, line);
			len = 0;
		}
	}
	if (len) {
		printf("LV CAM: dump s%u %s:%s\\n", cr_sess, name, line);
	}
}

static void
cam_rdi_dump(void)
{
	cam_rdi_dump1("vfe", cr_vfe, 0, 0xd00);
	cam_rdi_dump1("csid", cr_csid, 0x400, 0x600);
	cam_rdi_dump1("ispif", cr_ispif, 0, 0x400);
	cam_rdi_dump1("vbif", cr_vbif, 0, 0x300);
	cam_rdi_dump1("mmcc", cam_mmcc, 0x3600, 0x3700);
	cam_rdi_dump1("mmcc2", cam_mmcc, 0x3c00, 0x3c80);
}
'''),
('''	if (!cam_smmu()) {
		return false;
	}
	/* clocks: GPLL0 into MMSS, the sources, the power domain, the branches */''', '''	if (!cam_smmu()) {
		return false;
	}
	{       /* DIAG (mk_camrdi_diag.py) */
		uint32_t rtry = 0;
		(void)PE_parse_boot_argn("lv_cam_rtry", &rtry, sizeof(rtry));
		cr_sess++;
		cr_variant = rtry && cr_sess >= 2 ? (cr_sess - 2) % 4 : 0;
		uint32_t cbp = cam_diag_cbp();
		if (cr_variant == 1 && cbp != 0) {
			uint32_t fsr = smmub_rd(cbp + 0x58);
			smmub_wr(cbp + 0x58, fsr);
			if (fsr & (1u << 30)) {
				smmub_wr(cbp + 0x08, 1);        /* RESUME: terminate the stalled transaction */
			}
			printf("LV CAM: rtry: bank FSR 0x%x cleared%s\\n", fsr, (fsr & (1u << 30)) ? ", stalled one terminated" : "");
		}
	}
	/* clocks: GPLL0 into MMSS, the sources, the power domain, the branches */'''),
('''	printf("LV CAM: rdi: path set (buffer 0x%llx, ispif rdi0 status before 0x%x)\\n", cr_buf_pa, idle);''',
 '''	printf("LV CAM: rdi: path set (buffer 0x%llx, ispif rdi0 status before 0x%x)\\n", cr_buf_pa, idle);
	cam_rdi_diag("start");                  /* DIAG (mk_camrdi_diag.py) */'''),
('''		uint64_t ns = 0;
		absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
		if (ns / 1000000000ull >= said + 5) {''', '''		uint64_t ns = 0;
		absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
		if (cr_sess <= 2 && !dumped && ns > 1500000000ull) {    /* DIAG (mk_camrdi_diag.py) */
			dumped = true;
			cam_rdi_dump();
		}
		if (ns / 1000000000ull >= said + 5) {'''),
('''	uint32_t sof = 0, done = 0, ovf = 0, said = 0, nset = 0;
	int werr = 0;''', '''	uint32_t sof = 0, done = 0, ovf = 0, said = 0, nset = 0;
	int werr = 0;
	bool dumped = false;                    /* DIAG (mk_camrdi_diag.py) */'''),
('''	wr(cr_vfe, 0xcec, 1);                                   /* write master 0 off */
	wr(cr_vfe, 0x400, 1);
	bool halted = cam_irq_wait(cr_vfe, 0x070, 1u << 8, 100);
	wr(cr_vfe, 0x400, 0);''', '''	cam_rdi_diag("stop");                   /* DIAG (mk_camrdi_diag.py) */
	wr(cr_vfe, 0xcec, 1);                                   /* write master 0 off */
	bool halted = false;
	if (cr_variant != 3) {
		wr(cr_vfe, 0x400, 1);
		halted = cam_irq_wait(cr_vfe, 0x070, 1u << 8, 100);
		wr(cr_vfe, 0x400, 0);
	}'''),
('''	wr(cr_csid, 0x400 + 0x010, 0x7fff);
	IOSleep(2);
	cam_rdi_clk_off();
	/* the frame */''', '''	wr(cr_csid, 0x400 + 0x010, 0x7fff);
	IOSleep(2);
	if (cr_variant != 2) {                  /* DIAG (mk_camrdi_diag.py) */
		cam_rdi_clk_off();
	}
	/* the frame */'''),
])
print('ok')
