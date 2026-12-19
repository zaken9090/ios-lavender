"""DIAG: lv:cpw WORD VALUE: a word of the CPP message's header takes this value in every frame (WORD 0: none again)."""
import sys
root = sys.argv[1]
p = root + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
o = '	m[790 + 63 * n] = CP_TRAILER;\n	return 791 + 63 * n;\n'
assert s.count(o) == 1
s = s.replace(o, '''	for (uint32_t i = 0; i < cpw_n; i++) {
		m[cpw_i[i]] = cpw_v[i];
	}
''' + o)
o = '/* the message of a frame; pl: in y'
assert s.count(o) == 1
s = s.replace(o, '''static uint32_t cpw_i[512], cpw_v[512], cpw_n;
void lv_cpw(uint32_t i, uint32_t v);
void
lv_cpw(uint32_t i, uint32_t v)
{
	uint32_t k = 0;
	if (i < 11 || i > 714) {
		cpw_n = 0;
		printf("LV CPP: DIAG header as built\\n");
		return;
	}
	while (k < cpw_n && cpw_i[k] != i) {
		k++;
	}
	if (k == 512) {
		return;
	}
	cpw_v[k] = v;
	cpw_i[k] = i;
	OSMemoryBarrier();
	cpw_n = k == cpw_n ? k + 1 : cpw_n;
}

''' + o)
open(p, 'w', newline='\n').write(s)
p = root + '/bsd/dev/sweet_usb.c'
s = open(p, newline='').read()
o = '	} else if (strcmp(cmd, "lv:camid") == 0) {\n'
assert s.count(o) == 1
s = s.replace(o, '''	} else if (strncmp(cmd, "lv:cpw ", 7) == 0) {
		extern void lv_cpw(uint32_t i, uint32_t v);
		const char *a = cmd + 7;                /* WORD VALUE (hex) pairs */
		while (*a != 0) {
			uint32_t n[2] = { 0, 0 };
			for (unsigned k = 0; k < 2; k++) {
				while (*a == ' ') {
					a++;
				}
				for (; *a != 0 && *a != ' '; a++) {
					n[k] = n[k] * (k ? 16 : 10) + (uint32_t)(*a <= '9' ? *a - '0' : (*a | 32) - 'a' + 10);
				}
			}
			lv_cpw(n[0], n[1]);
			while (*a == ' ') {
				a++;
			}
		}
''' + o)
open(p, 'w', newline='\n').write(s)
print("ok")
p = root + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
o = '	OSMemoryBarrier();\n	cam_lsc_state[f] = ok ? 1 : 2;\n'
assert s.count(o) == 1
s = s.replace(o, '''	for (uint32_t j = 0; ok && j < 52; j++) {
		const uint16_t *m = &cam_lsc[f][j / 13][17 * (j % 13)];
		printf("LV LSCM %u %u: %u %u %u %u %u %u %u %u %u %u %u %u %u %u %u %u %u\\n", j / 13, j % 13, m[0], m[1], m[2], m[3], m[4], m[5], m[6],
		    m[7], m[8], m[9], m[10], m[11], m[12], m[13], m[14], m[15], m[16]);
	}
''' + o)
open(p, 'w', newline='\n').write(s)
# lv:vfw OFF VALUE (hex both): a VFE0 register of the defect pixel blocks, written at every start of frame
p = root + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
o = '		if (vf_lsc_done != lsc_gen'
assert s.count(o) == 1
s = s.replace(o, '''		for (uint32_t i = 0; i < vfw_n; i++) {
			wr(cr_vfe, vfw_o[i], vfw_v[i]);
		}
''' + o)
o = 'static void\nvf_irq(uint32_t s0)\n{\n'
assert s.count(o) == 1
s = s.replace(o, '''static uint32_t vfw_o[64], vfw_v[64], vfw_n;
void lv_vfw(uint32_t o, uint32_t v);
void
lv_vfw(uint32_t o, uint32_t v)
{
	uint32_t k = 0;
	if ((o & 3) != 0 || !(o == 0x040 || (o >= 0x4e0 && o <= 0x51c) || (o >= 0x5c4 && o <= 0x648) || (o >= 0xcb4 && o <= 0xcdc))) {
		printf("LV VFE: DIAG vfw: not 0x%x\\n", o);
		return;
	}
	while (k < vfw_n && vfw_o[k] != o) {
		k++;
	}
	if (k < 64) {
		printf("LV VFE: DIAG vfw 0x%x: 0x%x -> 0x%x\\n", o, vf_on ? rd(cr_vfe, o) : 0, v);
		vfw_v[k] = v;
		vfw_o[k] = o;
		OSMemoryBarrier();
		vfw_n = k == vfw_n ? k + 1 : vfw_n;
	}
}

''' + o)
open(p, 'w', newline='\n').write(s)
p = root + '/bsd/dev/sweet_usb.c'
s = open(p, newline='').read()
o = '	} else if (strncmp(cmd, "lv:cpw ", 7) == 0) {\n'
assert s.count(o) == 1
s = s.replace(o, '''	} else if (strncmp(cmd, "lv:vfw ", 7) == 0) {
		extern void lv_vfw(uint32_t o, uint32_t v);
		const char *a = cmd + 7;
		uint32_t n[2] = { 0, 0 };
		for (unsigned k = 0; k < 2; k++) {
			while (*a == ' ') {
				a++;
			}
			for (; *a != 0 && *a != ' '; a++) {
				n[k] = n[k] * 16 + (uint32_t)(*a <= '9' ? *a - '0' : (*a | 32) - 'a' + 10);
			}
		}
		lv_vfw(n[0], n[1]);
''' + o)
open(p, 'w', newline='\n').write(s)
# lv:vfw f00 BITS: 1 gamma straight (x 8), 2 no colour matrix, 4 no white balance, 8 no shading mesh, 10 demosaic tables zero; the path starts anew
p = root + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
def sub(o, n):
    global s
    assert s.count(o) == 1, o[:60]
    s = s.replace(o, n)
sub('''	uint32_t k = 0;
	if ((o & 3) != 0 ||''', '''	uint32_t k = 0;
	if (o == 0xf00) {
		vfw_mode = v;
		OSMemoryBarrier();
		vf_gen = ~vf_want_gen;
		return;
	}
	if ((o & 3) != 0 ||''')
sub('''/* gamma (COLOR bit 3): the NEON path's curve''', '''static volatile uint32_t vfw_mode;
/* gamma (COLOR bit 3): the NEON path's curve''')
sub('''	if (e[511] == 0) {
		uint32_t prev = 0;''', '''	if (e[511] == 0 || 1) {
		uint32_t prev = 0;''')
sub('''			y = y > 16383 ? 16383 : y;
			if (i > 0) {''', '''			if (vfw_mode & 1) {
				y = x * 8;
			}
			y = y > 16383 ? 16383 : y;
			if (i > 0) {''')
sub('''	const uint32_t gb = vf_gain_b << 16 | vf_gain_g;
	if (vf_hot_on()''', '''	const uint32_t gr = vfw_mode & 4 ? 128 : vf_gain_r;
	const uint32_t gb = vfw_mode & 4 ? 128 << 16 | 128 : vf_gain_b << 16 | vf_gain_g;
	if (vf_hot_on()''')
s = s.replace('	wr(cr_vfe, 0x700, vf_gain_r);\n', '	wr(cr_vfe, 0x700, gr);\n').replace('	wr(cr_vfe, 0x710, vf_gain_r);\n', '	wr(cr_vfe, 0x710, gr);\n')
sub('(uint32_t)vf_ccm[i] & 0xfff);', '(uint32_t)(vfw_mode & 2 ? (i % 4 == 0 ? 128 : 0) : vf_ccm[i]) & 0xfff);')
sub('(vf_lsc(true) ? 0x706 : 0x606)', '(!(vfw_mode & 8) && vf_lsc(true) ? 0x706 : 0x606)')
sub('	vf_dmi32(0x116, 64, NULL, 0x40000, 16);\n', '	vf_dmi32(0x116, 64, NULL, vfw_mode & 16 ? 0 : 0x40000, vfw_mode & 16 ? 0 : 16);\n')
sub('	vf_dmi32(0x117, 64, NULL, 0x40000, 16);\n', '	vf_dmi32(0x117, 64, NULL, vfw_mode & 16 ? 0 : 0x40000, vfw_mode & 16 ? 0 : 16);\n')
open(p, 'w', newline='\n').write(s)
# where the encoder's buffers lie in the window; map and unmap near the address that faulted
p = root + '/iokit/Kernel/arm/LavenderVenus.cpp'
s = open(p, newline='').read()
sub('''	LOG("t=%u ENC LOAD/START done", ms());
''', '''	LOG("t=%u ENC LOAD/START done", ms());
	for (unsigned i = 0; i < e->nintl; i++) {
		LOG("DIAG ENC %#x internal %u at %#x size %#x", e->sid, i, e->intl[i].iova, e->intl[i].size);
	}
	LOG("DIAG ENC %#x inputs %#x %#x outputs %#x %#x", e->sid, e->in[0].iova, e->in[1].iova, e->out[0].iova, e->out[1].iova);
''')
sub('''	IOLockLock(s_iommu_lock);
	uint32_t span = (total + 4096 + 0xfffff) & ~0xfffffu;  /* as iommu_map: a guard page, whole granules */
''', '''	if (iova <= 0xc0d00000u) {
		LOG("DIAG t=%u unmap %#x + %#x", ms(), iova, total);
	}
	IOLockLock(s_iommu_lock);
	uint32_t span = (total + 4096 + 0xfffff) & ~0xfffffu;  /* as iommu_map: a guard page, whole granules */
''')
open(p, 'w', newline='\n').write(s)
# lv:vfw f00 bits 20: no CPP, 40: no hot pixel block
p = root + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
sub('	if (!lv_cam_cpp_enabled() || (W & 15) != 0', '	if ((vfw_mode & 0x20) != 0 || !lv_cam_cpp_enabled() || (W & 15) != 0')
sub('| (vf_hot_on() ? 0x40 : 0));', '| (vf_hot_on() && !(vfw_mode & 0x40) ? 0x40 : 0));')
open(p, 'w', newline='\n').write(s)
# the bytes behind the frame in raw buffer 0 (0xa5 since the session's start): changed ones are writes past the end
p = root + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
import re
m = re.search(r'\n(\t+)printf\("LV CAM: live: %u s: start of frame', s)
assert m
s = s[:m.start() + 1] + '''			{
				uint32_t past = 0;
				for (uint32_t o = RDI_STRIDE * RDI_H; o + 8 <= RDI_BUF; o += 8) {
					past += *(volatile uint64_t *)(cr_buf + o) != RDI_MARK;
				}
				printf("LV CAM: DIAG behind raw buffer 0's frame: %u of %u words changed\\n", past, (RDI_BUF - RDI_STRIDE * RDI_H) / 8);
			}
''' + s[m.start() + 1:]
open(p, 'w', newline='\n').write(s)
# lv:vfw f00 bits 100, 200, 400: grey from red, green, blue alone (the matrix' input)
p = root + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
sub('(uint32_t)(vfw_mode & 2 ? (i % 4 == 0 ? 128 : 0) : vf_ccm[i]) & 0xfff);',
    '(uint32_t)(vfw_mode & 0x700 ? (i % 3 == (vfw_mode & 0x100 ? 2 : vfw_mode & 0x200 ? 0 : 1) ? 128 : 0) : vfw_mode & 2 ? (i % 4 == 0 ? 128 : 0) : vf_ccm[i]) & 0xfff);')
open(p, 'w', newline='\n').write(s)
# lv:vfw f00 bits 800: linearization cfg 0; 1000: demux cfg as the vendor's; 2000: CSID core control with bits 1, 2
p = root + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
sub('	wr(cr_vfe, 0x4dc, 1);\n', '	wr(cr_vfe, 0x4dc, vfw_mode & 0x800 ? 0 : 1);\n')
sub('static volatile uint32_t vfw_mode;\n', '')
sub('/* linearization (LENS bit 1)', 'static volatile uint32_t vfw_mode;\n/* linearization (LENS bit 1)')
sub('	wr(cr_vfe, 0x560, 1);\n', '''	wr(cr_vfe, 0x560, vfw_mode & 0x1000 ? 0x07000701 : 1);
	wr(cr_csid, 0x400 + 0x008, ((cam_front ? 2u : 1u) << 17) | (vfw_mode & 0x2000 ? 0xf : 9));
''')
open(p, 'w', newline='\n').write(s)
# lv:vfw f00 bits 4000: no linearization, 8000: no demux, 10000: the vendor's demosaic configuration, 20000: the vendor's 0x71c, 0x720
p = root + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
sub('''	wr(cr_vfe, 0x048, 0x2a);
	wr(cr_vfe, 0x04c, 0x19);
''', '''	wr(cr_vfe, 0x040, rd(cr_vfe, 0x040) & ~((vfw_mode >> 13) & 6));
	wr(cr_vfe, 0x6e8, vfw_mode & 0x10000 ? 0x09a00321 : 0);
	wr(cr_vfe, 0x71c, vfw_mode & 0x20000 ? 0x8000 : 0);
	wr(cr_vfe, 0x720, vfw_mode & 0x20000 ? 0x8000066 : 0);
	wr(cr_vfe, 0x048, 0x2a);
	wr(cr_vfe, 0x04c, 0x19);
''')
open(p, 'w', newline='\n').write(s)
# 40000: BUS_IO_FORMAT 0 as before 1536, 80000: demux gain 4x (gamma straight x2 with bit 1), 100000: the gain in the linearization
p = root + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
sub('''	wr(cr_vfe, 0x564, 0x04000400);
	wr(cr_vfe, 0x568, 0x04000400);
''', '''	wr(cr_vfe, 0x564, vfw_mode & 0x80000 ? 0x10001000 : 0x04000400);
	wr(cr_vfe, 0x568, vfw_mode & 0x80000 ? 0x10001000 : 0x04000400);
	if (vfw_mode & 0x40000) {
		wr(cr_vfe, 0x088, 0);
	}
	printf("LV VFE: io format 0x%x, core 0x%x, camif 0x%x\\n", rd(cr_vfe, 0x088), rd(cr_vfe, 0x050), rd(cr_vfe, 0x47c));
''')
sub('''				y = x * 8;
			}
			y = y >''', '''				y = x * (vfw_mode & 0x180000 ? 2 : 8);
			}
			y = y >''')
sub('''	uint64_t q = (uint64_t)g256 * 8 * 16383 / span; ''', '''	if (vfw_mode & 0x100000) {
		g256 *= 4;
	}
	uint64_t q = (uint64_t)g256 * 8 * 16383 / span; ''')
open(p, 'w', newline='\n').write(s)
# an empty picture (all zeros: green) on its way to a JPEG or through the scaler, and all the transfers of full photos
p = root + '/iokit/Kernel/arm/LavenderM2Scaler.cpp'
s = open(p, newline='').read()
look = '''/* DIAG (mk_cpwdiag.py): how many of 64 samples of the first plane are not 0 */
static uint32_t
lv_look(const uint8_t *y, uint32_t bpr, uint32_t w, uint32_t h)
{
	uint32_t k = 0;
	for (uint32_t i = 0; y != NULL && i < 64; i++) {
		k += y[(uint64_t)(h * (2 * (i / 8) + 1) / 16) * bpr + w * (2 * (i % 8) + 1) / 16] != 0;
	}
	return k;
}

'''
i = s.index('out:\n	/* lavender (mk_m2slog.py)')
f = s.rindex('\n}\n', 0, i) + 3
s = s[:f] + '\n' + look + s[f:]
sub('''	if (n < s_m2s_log || r != kIOReturnSuccess || newkind) {
''', '''	if (s.s != NULL && d.s != NULL && s.va != NULL && d.va != NULL && s.s->pixelFormat != 'BGRA' && d.s->pixelFormat != 'BGRA') {
		const uint32_t ks = lv_look((const uint8_t *)s.va + s.s->planes[0].offset, s.s->planes[0].bytesPerRow, s.s->width, s.s->height);
		const uint32_t kd = lv_look((const uint8_t *)d.va + d.s->planes[0].offset, d.s->planes[0].bytesPerRow, d.s->width, d.s->height);
		if (ks == 0 || kd == 0 || s.s->width >= 3000 || d.s->width >= 3000) {
			LOG("DIAG%s transfer %u by %s: surface %u %ux%u pool %d (%u of 64) -> %u %ux%u pool %d (%u of 64)", ks == 0 || kd == 0 ? " EMPTY" : "",
			    n, who, sid, s.s->width, s.s->height, s.s->gpuPool, ks, did, d.s->width, d.s->height, d.s->gpuPool, kd);
		}
	}
	if (n < s_m2s_log || r != kIOReturnSuccess || newkind) {
''')
open(p, 'w', newline='\n').write(s)
import glob
for p in glob.glob(root + '/iokit/Kernel/arm/*.cpp'):
    s = open(p, newline='').read()
    if 'lvj_request(const uint8_t *rq, uint32_t *len, const char *who, uint32_t n)\n{' not in s:
        continue
    sub('static IOReturn\nlvj_request(const uint8_t *rq', look + 'static IOReturn\nlvj_request(const uint8_t *rq')
    sub('''			bool hw = s_jpeg_hw != 0 && sub == 0''', '''			if (w >= 1000) {
				const uint32_t k = lv_look(src.y, src.ybpr, w, h);
				LOG("DIAG%s encode %u by %s: surface %u %ux%u pool %d (%u of 64)", k == 0 ? " EMPTY" : "", n, who, s->id, w, h, s->gpuPool, k);
			}
			bool hw = s_jpeg_hw != 0 && sub == 0''')
    open(p, 'w', newline='\n').write(s)
# longer lists of user return addresses in the profile
p = root + '/osfmk/kern/exception.c'
s = open(p, newline='').read()
sub('lvp_top(name, "u stk", all, m, 60, map);', 'lvp_top(name, "u stk", all, m, 220, map);')
open(p, 'w', newline='\n').write(s)
