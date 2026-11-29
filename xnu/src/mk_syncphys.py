"""lavender: pmap_sync_page_attributes_phys() for pages above 4 GiB (patch 1195).

Run wc1 (xnu 1194, lv_wctest=1): the phone stopped inside pmap_set_cache_attributes() on a single page at
0x12d430000. On the change from cacheable it calls pmap_sync_page_attributes_phys(pn), which does
flush_dcache((vm_offset_t) (pp << PAGE_SHIFT), ...): pp is a 32-bit ppnum_t, so the shift is done in 32 bits
and a page from 4 GiB up becomes a physical address below the RAM (0x2d430000); phystokv_range() then
panics "illegal PA", and with the panic log disabled on this platform the phone just stops. On Apple's
SoCs flush_dcache() is a barrier only (__ARM_COHERENT_IO__), so upstream never meets it; SWEET is not
IO-coherent. It is the only such shift in osfmk/arm. The same stop ended runs sx3 and sx5 (GPU buffers made
write-combined), and any other user of this call on a page above 4 GiB.

usage: python mk_syncphys.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/osfmk/arm/pmap/pmap.c', '''	flush_dcache((vm_offset_t) (pp << PAGE_SHIFT), PAGE_SIZE, TRUE);
''', '''	/* lavender (mk_syncphys.py): ptoa - ppnum_t is 32 bits, the shift overflowed for pages from 4 GiB up */
	flush_dcache((vm_offset_t) ptoa(pp), PAGE_SIZE, TRUE);
''')
print('ok')
