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
