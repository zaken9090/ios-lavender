r"""lavender: the backlight follows its level over the whole range (patch 1368).

The user's report (twice, 2026-12-10): the brightness slider "makes a big jump near 95 %", and before that
"nothing changes above 80 %". Measured with DIAG lv:wled (mk_dispdiag.py), the phone idle, battery power against
the raw WLED level: it rises evenly up to level 0x700, stays flat from 0x700 to 0xDFF, jumps at 0xE00 and rises
again - the values of 0xE00..0xFFF lie on the line of the first part. With the slider's curve 0xE00 is 95.7 %.

The cause: PM660L's WLED has an automatic light-load mode of its boost converter (LCD auto PFM, control register
0x5C: bit 7 on, low four bits a threshold compared with the top four bits of the level). The bootloader leaves
the threshold at 0xD - auto PFM up to level 0xDFF, and in that mode the converter cannot give more than the
current of about level 0x700. Linux's qpnp-wled sets the threshold to 1 at probe (its default
"qcom,lcd-auto-pfm-thresh"); we never did.

Now the kernel writes it once at start: lv_wled_pfm=N threshold N (default 1, as Linux), lv_wled_pfm=16 leaves the
register as the bootloader set it.

usage: python mk_wledpfm.py XNU_TREE   (after mk_blankkeep.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(p, newline='').read()
old = '''	if (fDsi != NULL || fWled) {
		if (fDsi != NULL) {
'''
new = '''	if (fWled) {
		/* lavender (mk_wledpfm.py): the boost converter's auto PFM threshold as Linux sets it (lv_wled_pfm) */
		uint32_t thr = 1;
		uint8_t pfm = 0;
		(void)PE_parse_boot_argn("lv_wled_pfm", &thr, sizeof(thr));
		int pr = lv_pmic_byte(0, LV_WLED_CTRL + 0x5c, &pfm);
		if (pr == 0 && thr < 16 && (pfm & 0x0f) != thr) {
			uint8_t now = (uint8_t)((pfm & 0xf0) | thr);
			pr = lv_pmic_byte(1, LV_WLED_CTRL + 0x5c, &now);
			IOLog("LV WLED: auto PFM %#x -> %#x: %d (lv_wled_pfm)\\n", pfm, now, pr);
		} else {
			IOLog("LV WLED: auto PFM %#x left (read %d, lv_wled_pfm %u)\\n", pfm, pr, thr);
		}
	}
	if (fDsi != NULL || fWled) {
		if (fDsi != NULL) {
'''
assert s.count(old) == 1, s.count(old)
s = s.replace(old, new)
open(p, 'w', newline='').write(s)
print('ok')
