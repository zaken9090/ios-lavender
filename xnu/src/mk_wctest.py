"""lavender: step-by-step test of making a page write-combined (patch 1194, boot-arg lv_wctest=1; off by default).

Runs sx3 (write-combined IOBMD) and sx5 (xnu 1193, pmap_set_cache_attributes on a buffer's pages) both
stopped the phone at the first GPU buffer, USB dead, nothing in the log after the client's open. This
does the same steps once, on the first RedwoodGPU client open (USB is up then), each logged and followed by
a 400 ms sleep so the line gets out before the next step: a one-page IOBMD, its page's attribute, the
page made write-combined, written and read through the kernel's view, the default given back, freed;
then the same for 16 pages. The last line seen names the step that stops the phone.

usage: python mk_wctest.py XNU_TREE   (after mk_gpusmmuwc2.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


rg = f'{tree}/iokit/Kernel/arm/RedwoodGPU.cpp'
patch(rg, '''bool
RedwoodGPUUserClient::start(IOService * provider)
{''', '''/* lavender (mk_wctest.py): boot-arg lv_wctest=1 - where does making a page write-combined stop the phone? */
static void
lv_wctest_one(uint32_t pages)
{
	IOBufferMemoryDescriptor * m = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
	    kIODirectionInOut | kIOMemoryKernelUserShared, (vm_size_t) pages * PAGE_SIZE, PAGE_SIZE);

	if (m == NULL) {
		IOLog("LVWC %u: no IOBMD\\n", pages);
		return;
	}
	volatile uint32_t * k = (volatile uint32_t *) m->getBytesNoCopy();
	IOByteCount len = 0;
	addr64_t pa = m->getPhysicalSegment(0, &len, kIOMemoryMapperNone);
	IOLog("LVWC %u: IOBMD kva %p pa %#llx (%llu contiguous) attr %#x, PAGE_SIZE %u\\n", pages, k, pa, (uint64_t) len,
	    pmap_cache_attributes((ppnum_t) atop_64(pa)), (unsigned) PAGE_SIZE);
	IOSleep(400);
	IOLog("LVWC %u: push out of the cache\\n", pages);
	IOSleep(400);
	redwood_gpu_to_memory((void *) k, (uint64_t) pages * PAGE_SIZE);
	IOLog("LVWC %u: pmap_set_cache_attributes(first page, WCOMB) next\\n", pages);
	IOSleep(400);
	pmap_set_cache_attributes((ppnum_t) atop_64(pa), LV_WIMG_WCOMB);
	IOLog("LVWC %u: first page attr now %#x\\n", pages, pmap_cache_attributes((ppnum_t) atop_64(pa)));
	IOSleep(400);
	k[0] = 0x12345678;
	IOLog("LVWC %u: written through the kernel's view, read back %#x\\n", pages, k[0]);
	IOSleep(400);
	if (pages > 1) {
		IOLog("LVWC %u: the other pages\\n", pages);
		IOSleep(400);
		lv_pages_wimg(m, (uint64_t) pages * PAGE_SIZE, LV_WIMG_WCOMB);
		IOLog("LVWC %u: all write-combined\\n", pages);
		IOSleep(400);
	}
	lv_pages_wimg(m, (uint64_t) pages * PAGE_SIZE, LV_WIMG_DEFAULT);
	IOLog("LVWC %u: default back: attr %#x; freeing\\n", pages, pmap_cache_attributes((ppnum_t) atop_64(pa)));
	IOSleep(400);
	m->release();
	IOLog("LVWC %u: done\\n", pages);
	IOSleep(400);
}

bool
RedwoodGPUUserClient::start(IOService * provider)
{''')
patch(rg, '''		if (opens++ < 32) {
			IOLog("RedwoodGPU: client %s (open %u)\\n", name, opens);
		}''', '''		if (opens++ < 32) {
			IOLog("RedwoodGPU: client %s (open %u)\\n", name, opens);
		}
		uint32_t wctest = 0;
		if (opens == 1 && PE_parse_boot_argn("lv_wctest", &wctest, sizeof(wctest)) && wctest) {
			IOSleep(1000);
			lv_wctest_one(1);
			lv_wctest_one(16);
		}''')
print('ok')
