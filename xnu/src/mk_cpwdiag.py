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
