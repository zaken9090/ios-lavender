"""lavender: a new IOSurface's zeroes go to memory at once (patch 1224; boot-arg lv_surf_zflush=0: as before).

SweetSurface zeroes the memory of a new kernel-memory surface with bzero through the kernel's cached mapping.
Those lines stayed dirty in a CPU's data cache. Since xnu 1220 (mk_smmuarena.py) the GPU draws into and reads
arena surfaces as they are; when such a dirty line of zeroes was evicted later, it overwrote what the GPU had
drawn there: black boxes in the shapes of the lock screen's battery icon and date/clock widget, flickering as
they were drawn again (user photos and video 2026-12-01). Before xnu 1219 the idle path cleaned and
invalidated every cache at each WFI, before the GPU drew (lv_idle_flush=1: no boxes; lv_smmu_arena=0: no
boxes). Now the new surface's range is cleaned and invalidated (dc civac) right after the bzero, for arena and
IOBufferMemoryDescriptor surfaces: once per surface, at creation.
(A first try cleaned at every write unlock instead: it wrote such stale zero lines over AegirPoster's content
and AegirPoster crashed in a loop, run wc1.)

usage: python mk_zeroflush.py XNU_TREE   (after mk_haptics.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/SweetSurface.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


# the helper, before the function that makes the memory (first use of sweet_arena_take)
sub('''/* Contiguous memory of size bytes from the arena for s, or NULL. */''', '''/* lavender (mk_zeroflush.py): a new surface's zeroes out of this CPU's cache, before the GPU or a task uses it */
extern "C" void sweet_dcache_flush(vm_offset_t addr, unsigned length);  /* osfmk/arm/caches.c: dc civac */
static uint32_t lv_zflush_on = 99;

static void
lv_zeroes_out(void *va, uint64_t len)
{
	if (lv_zflush_on == 99) {
		lv_zflush_on = 1;
		(void)PE_parse_boot_argn("lv_surf_zflush", &lv_zflush_on, sizeof(lv_zflush_on));
	}
	if (lv_zflush_on && va != NULL && len != 0 && len < (1ull << 31)) {
		sweet_dcache_flush((vm_offset_t)va, (unsigned)len);
	}
}

/* Contiguous memory of size bytes from the arena for s, or NULL. */''')
sub('''			bzero((void *)s->kernelAddress(), (size_t)s->arenaUnits * SWEET_ARENA_UNIT);''',
    '''			bzero((void *)s->kernelAddress(), (size_t)s->arenaUnits * SWEET_ARENA_UNIT);
			lv_zeroes_out((void *)s->kernelAddress(), (uint64_t)s->arenaUnits * SWEET_ARENA_UNIT);''')
sub('''			bzero(mem->getBytesNoCopy(), s->allocSize);''', '''			bzero(mem->getBytesNoCopy(), s->allocSize);
			lv_zeroes_out(mem->getBytesNoCopy(), s->allocSize);''')
open(p, 'w', newline='\n').write(s)
print('ok')
