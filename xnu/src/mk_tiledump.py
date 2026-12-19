"""lavender DIAG: lv_ave_dump=N: the coded bytes of a photo's tile N in the log, hexadecimal (removed afterwards)"""
import sys
p = sys.argv[1] + '/iokit/Kernel/arm/LavenderAve.cpp'
s = open(p, newline='').read()
a = '''	while ((pic || kind == LV_VENC_PARAMS) && bits != NULL && ave_nal(bits, len, &pos, &st, &n)) {
'''
assert s.count(a) == 1
s = s.replace(a, '''	static int dump = -2;
	if (dump == -2) {
		dump = -1;
		PE_parse_boot_argn("lv_ave_dump", &dump, sizeof(dump));
	}
	if (dump >= 0 && pic && fTile && fW == 512 && f->fno == (uint32_t)dump && len < 100000) {
		char line[170];
		for (uint32_t at = 0; at < len; at += 80) {
			uint32_t k = 0;
			for (; k < 80 && at + k < len; k++) {
				static const char hx[] = "0123456789abcdef";
				line[2 * k] = hx[bits[at + k] >> 4];
				line[2 * k + 1] = hx[bits[at + k] & 15];
			}
			line[2 * k] = 0;
			IOLog("LVTD %05x %s\\n", at, line);
			if ((at / 80) % 32 == 31) {
				IOSleep(4);
			}
		}
		IOLog("LVTD END %u\\n", len);
	}
''' + a)
open(p, 'w', newline='\n').write(s)
