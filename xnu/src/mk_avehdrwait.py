"""lavender: the encoder does not write over a coded frame iOS has not taken yet (patch 1497).

Slo-mo records with three coded buffers at 60 frames a second. LavenderAve takes the next buffer whose header the
bundle has cleared (it zeroes a header once it has taken that frame). When none was clear it used one again at once:
the frame in it, not taken yet, was overwritten - 36 to 79 times in a recording of 340 to 390 frames (runs ab1217o,
ab1217n, the user's test of 2026-12-17: "the video came out broken"). Now the call waits up to lv_ave_hdrwait ms
(40) for a header to clear, and only then uses a buffer again.

usage: python mk_avehdrwait.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderAve.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:70])
    s = s.replace(a, b)


sub('''	if (pn == AVE_PLANES && alt != AVE_PLANES) {
		pn = alt;
''', '''	{
		/* lavender (mk_avehdrwait.py): wait for the bundle to take a coded frame before one is written over */
		static int hw = -1;
		if (hw < 0) {
			hw = 40;
			PE_parse_boot_argn("lv_ave_hdrwait", &hw, sizeof(hw));
		}
		uint32_t waited = 0;
		for (; pn == AVE_PLANES && alt != AVE_PLANES && waited < (uint32_t)hw; waited += 2) {
			IOSleep(2);
			busy = 0;
			IOLockLock(fLock);
			for (uint32_t i = 0; i < AVE_SLOTS; i++) {
				busy |= fFly[i].busy ? 1u << fFly[i].plane : 0u;
			}
			IOLockUnlock(fLock);
			for (uint32_t k = 0; k < AVE_PLANES && pn == AVE_PLANES; k++) {
				uint32_t c = (fNext + k) % AVE_PLANES;
				uint8_t *hv = fHdrS[c] != NULL && fHdrS[c]->allocSize >= AVE_HDR_MIN ? (uint8_t *)fHdrS[c]->kernelAddress() : NULL;
				if (hv == NULL || fCodedS[c] == NULL || (busy & (1u << c)) != 0) {
					continue;
				}
				sweet_dcache_flush((vm_offset_t)(hv + 0x180), 4);
				if (ave_u32(hv, 0x180) == 0) {
					pn = c;
				}
			}
		}
		static uint32_t waits, told;
		if (waited != 0 && (++waits <= 3 || waits % 100 == 0) && told++ < 40) {
			LOG("client %u frame %u seq %u: waited %u ms for a coded header (%s; %u waits)", fClient, fno, seq, waited,
			    pn != AVE_PLANES ? "cleared" : "none", waits);
		}
	}
	if (pn == AVE_PLANES && alt != AVE_PLANES) {
		pn = alt;
''')
open(p, 'w', newline='').write(s)
print('mk_avehdrwait: ok')
