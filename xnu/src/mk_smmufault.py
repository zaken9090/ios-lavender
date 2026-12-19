"""lavender: one bad access of the video core no longer stops the camera.

Venus, the JPEG block and the raw outputs of VFE0 share a context bank of the MMSS SMMU. After a translation fault the bank
drops every access of all of them until somebody clears the fault (SCTLR.HUPCF is 0 after reset), and nobody did: after a few
photos in a row a single write of Venus failed, then no JPEG and no 12 megapixel frame reached the memory, Venus' own firmware
stopped on its watchdog, and the Camera had no video until the next boot.

Now an access that hits while a fault is recorded goes on as usual (HUPCF), and the message pump logs and clears the fault.

usage: python mk_smmufault.py XNU_TREE (after mk_darkchroma.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderVenus.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''	sw(cbp + 0x0, 0x67);                    /* SCTLR: M, TRE, AFE, CFRE, CFIE; CFCFG 0: faults terminate */
''', '''	sw(cbp + 0x0, 0x167);                   /* SCTLR: M, TRE, AFE, CFRE, CFIE, HUPCF (mk_smmufault.py); CFCFG 0: faults terminate */
''')
sub('	return sctlr == 0x67;\n', '	return sctlr == 0x167;\n')
sub('''/* ---------------------------------------------------------------- MMSS SMMU */
''', '''/* lavender (mk_smmufault.py): a recorded fault is logged with the table's view of the address, and cleared */
static void
iommu_fault_check(void)
{
	static uint32_t seen;
	if (!s_iommu) {
		return;
	}
	const uint32_t fsr = sr(s_cbp + 0x58);
	if ((fsr & 0xc00001fe) == 0) {
		return;
	}
	const uint32_t far = sr(s_cbp + 0x60);
	if (seen++ < 16) {
		uint64_t l2 = 0, l3 = 0, before = 0, after = 0;
		if (far >= IOVA_WIN) {
			const uint32_t i2 = (far - IOVA_WIN) >> 21, i3 = (far >> 12) & 511;
			l2 = pt_l2[i2];
			if (pt_l3[i2] != NULL) {
				l3 = pt_l3[i2][i3];
				before = i3 > 0 ? pt_l3[i2][i3 - 1] : 0;
				after = i3 < 511 ? pt_l3[i2][i3 + 1] : 0;
			}
		}
		LOG("t=%u SMMU fault %u: FSR %#x FAR %#x FSYNR0 %#x FSYNR1 %#x; level 2 %#llx, level 3 %#llx (before %#llx, after %#llx)",
		    ms(), seen, fsr, far, sr(s_cbp + 0x68), sr(s_cbp + 0x6c), l2, l3, before, after);
	}
	sw(s_cbp + 0x58, fsr);
}

/* ---------------------------------------------------------------- MMSS SMMU */
''')
sub('''		s_irq_pending = 0;
		drain();
''', '''		s_irq_pending = 0;
		iommu_fault_check();            /* (mk_smmufault.py) */
		drain();
''')
open(p, 'w', newline='\n').write(s)
print("ok")
