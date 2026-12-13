r"""lavender: the camera's SMMU stream entries written again at every RDI start (patch 1425).

Every live session after the first of a boot (photo -> video, camera reopened) got start-of-frame interrupts but
its write master only overflowed: nothing reached memory. The VFE, VBIF and the context bank read back the same as
in the first session (DIAG 1423); the one thing only the first session did was writing the stream entries (SMRs
0xc00-0xc03). The hypervisor shows them as still there; the MMSS SMMU loses its registers when its power domain
collapses between sessions (hardware controlled), and only entries written through the hypervisor again reach
the hardware. lv_cam_resmr=0: the old way (entries found: left alone).

usage: python mk_camresmr.py XNU_TREE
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
('''	uint32_t nsmr = smmu_rd(0x20) & 0xff, cb = ~0u, free_slot = ~0u;
	for (uint32_t i = 0; i < nsmr && i < 128; i++) {
		uint32_t smr = smmu_rd(0x800 + 4 * i);
		if (smr_hit(smr, 0xc00)) {
			printf("LV CAM: rdi: SMR%u 0x%08x passes the VFE already (S2CR 0x%08x)\\n", i, smr, smmu_rd(0xc00 + 4 * i));
			return true;
		}''', '''	uint32_t nsmr = smmu_rd(0x20) & 0xff, cb = ~0u, free_slot = ~0u;
	/* lavender (mk_camresmr.py): entries left from an earlier session are written again (invalid, then valid) */
	uint32_t resmr = 1;
	(void)PE_parse_boot_argn("lv_cam_resmr", &resmr, sizeof(resmr));
	unsigned again = 0;
	for (uint32_t i = 1; resmr && i < nsmr && i < 128; i++) {
		uint32_t smr = smmu_rd(0x800 + 4 * i);
		if ((smr >> 31) != 0 && (smr & 0x7fff) >= 0xc00 && (smr & 0x7fff) <= 0xc03 && ((smr >> 16) & 0x7fff) == 0) {
			uint32_t s2cr = smmu_rd(0xc00 + 4 * i);
			smmu_wr(0x800 + 4 * i, smr & 0x7fffffffu);
			smmu_wr(0xc00 + 4 * i, s2cr);
			smmu_wr(0x800 + 4 * i, smr);
			again++;
		}
	}
	for (uint32_t i = 0; i < nsmr && i < 128; i++) {
		uint32_t smr = smmu_rd(0x800 + 4 * i);
		if (smr_hit(smr, 0xc00)) {
			printf("LV CAM: rdi: SMR%u 0x%08x passes the VFE already (S2CR 0x%08x)%s\\n", i, smr, smmu_rd(0xc00 + 4 * i),
			    again ? "; the camera's entries written again" : "");
			return true;
		}'''),
])
print('ok')
