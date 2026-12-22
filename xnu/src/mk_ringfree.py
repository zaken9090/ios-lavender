"""lavender: the scaler's ring of 8-bit pictures really goes back to the GPU pool.

A surface made by sweet_surface_create_physical has two references: the maker's and the table's (the table counts one
user for it). The ring dropped its own after 5 s without a packed transfer, and when a slot's size changed; the table's
stayed, since no client's close ever drops it. So every pause of the packed preview (each camera mode that shows through
the ring, each video) left five pictures behind: 15 MB of the pool at 1080x1920. After a few dozen mode changes the pool
was full, m2s_twin found no room and every transfer to a packed surface failed: the camera's picture stood still.

- sweet_surface_retire_physical(): out of the table, no packed surface names it as its shown picture any more, the
  maker's reference dropped. The memory goes back when the last holder lets go.
- The ring's idle pass leaves a picture the display still holds for the next pass (5 s later).
- No room in the pool: the ring's pictures that the display does not hold go back first, then one more try.

usage: python mk_ringfree.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, subs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (rel, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch('iokit/Kernel/arm/SweetSurface.h', [
    ('''SweetSurface *sweet_surface_create_physical(uint64_t phys, uint32_t width,
''', '''void sweet_surface_retire_physical(SweetSurface *s);    /* lavender (mk_ringfree.py) */
SweetSurface *sweet_surface_create_physical(uint64_t phys, uint32_t width,
'''),
])

patch('iokit/Kernel/arm/SweetSurface.cpp', [
    ('''mach_port_name_t
sweet_surface_port_in_task(SweetSurface *s, task_t task)
''', '''/*
 * lavender (mk_ringfree.py): the end of a surface made by sweet_surface_create_physical. The table holds a reference
 * and a user of its own for it, which no client's close ever drops: without this the surface and its memory stayed
 * for good after the maker's release. A packed surface that named it as its shown picture forgets it (the id may
 * be given out again).
 */
void
sweet_surface_retire_physical(SweetSurface *s)
{
	if (s == NULL) {
		return;
	}
	IOLockLock(sweet_surface_lock);
	for (SweetSurface *t = sweet_surface_all; t != NULL; t = t->allNext) {
		if (t != s && t->showID == s->id) {
			t->showID = 0;
		}
	}
	IOLockUnlock(sweet_surface_lock);
	sweet_surface_put(s);
	s->release();
}

mach_port_name_t
sweet_surface_port_in_task(SweetSurface *s, task_t task)
'''),
])

patch('iokit/Kernel/arm/LavenderM2Scaler.cpp', [
    ('''	IOLockLock(s_m2s_lock);
	for (int i = 0; i < M2S_RING; i++) {
		OSSafeReleaseNULL(s_ring[i]);
	}
	IOLockUnlock(s_m2s_lock);
}
''', '''	bool kept = false;
	IOLockLock(s_m2s_lock);
	for (int i = 0; i < M2S_RING; i++) {
		if (s_ring[i] != NULL && lv_fb_holds(s_ring[i]) != 0) {
			kept = true;                    /* (mk_ringfree.py) still on the panel: the next pass */
			continue;
		}
		sweet_surface_retire_physical(s_ring[i]);
		s_ring[i] = NULL;
	}
	IOLockUnlock(s_m2s_lock);
	if (kept && s_ring_tc != NULL) {
		uint64_t dl = 0;
		clock_interval_to_deadline(5, kSecondScale, &dl);
		thread_call_enter_delayed(s_ring_tc, dl);
	}
}
'''),
    ('''	if (t != NULL && (t->width != w || t->height != h || t->pixelFormat != fmt)) {
		OSSafeReleaseNULL(s_ring[i]);
		t = NULL;
	}
''', '''	if (t != NULL && (t->width != w || t->height != h || t->pixelFormat != fmt)) {
		sweet_surface_retire_physical(s_ring[i]);       /* (mk_ringfree.py) */
		s_ring[i] = NULL;
		t = NULL;
	}
'''),
    ('''		uint64_t pa = topaz_gpu_pool_alloc(size, &va);
		if (pa == 0) {
			static uint32_t told;
			if (told++ < 4) {
				IOLog("LV M2S: no GPU pool room for a %ux%u picture\\n", w, h);
			}
			return NULL;
		}
''', '''		uint64_t pa = topaz_gpu_pool_alloc(size, &va);
		if (pa == 0) {
			/* (mk_ringfree.py) the ring's pictures that the display does not hold go back first */
			for (int k = 0; k < M2S_RING; k++) {
				if (s_ring[k] != NULL && lv_fb_holds(s_ring[k]) == 0) {
					sweet_surface_retire_physical(s_ring[k]);
					s_ring[k] = NULL;
				}
			}
			pa = topaz_gpu_pool_alloc(size, &va);
		}
		if (pa == 0) {
			static uint32_t told;
			if (told++ < 4) {
				IOLog("LV M2S: no GPU pool room for a %ux%u picture\\n", w, h);
			}
			return NULL;
		}
'''),
])
print('ok')
