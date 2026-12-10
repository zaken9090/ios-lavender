r"""lavender: where the GPU's buffer memory stays (patch 1369, a diagnostic line).

Seen 2026-12-10: swipes from the home screen to the Today view take the wired memory from 0.35 to 2.9 GB in three
minutes (the phone "glitches", then hangs), while the driver's own count of backboardd's buffers ("RedwoodGPU who")
goes back to 200 MB. So the memory is let go by the driver and still not free: somebody else holds it.

The 5 s "RedwoodGPU: buffers:" line gets a second one, totals since start:
  LVGB made N MB, let go N MB (N buffers), M of them (N MB) still held by somebody then (most R references),
  left L, kept N MB
"still held": the descriptor's retain count was above one when the driver released it - a mapping in the program
that was not taken away, or another owner.

usage: python mk_gpuleakstat.py XNU_TREE   (after mk_wledpfm.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/RedwoodGPU.cpp'
s = open(p, newline='').read()


def rep(old, new, count=1):
    global s
    assert s.count(old) == count, (old, s.count(old))
    s = s.replace(old, new)


rep('''/* lavender (mk_gpuwho.py): submissions and command words by process, under gGPULock */
''', '''/* lavender (mk_gpuleakstat.py): the buffers' memory made and let go, and what was still referenced when let go */
static struct {
	uint64_t made, let, held_bytes;
	uint32_t lets, held, most;
} gLvGB;

static void
lv_gb_release(IOMemoryDescriptor * memory, uint64_t size, bool own)
{
	if (own) {
		int rc = memory->getRetainCount();

		gLvGB.let += size;
		gLvGB.lets++;
		if (rc > 1) {
			gLvGB.held++;
			gLvGB.held_bytes += size;
			if ((uint32_t) rc > gLvGB.most) {
				gLvGB.most = (uint32_t) rc;
			}
		}
	}
	memory->release();
}

/* lavender (mk_gpuwho.py): submissions and command words by process, under gGPULock */
''')
rep('''				lv_pages_wimg(b->memory, b->size, LV_WIMG_DEFAULT);     /* (mk_gpusmmuwc2.py) */
			}
			b->memory->release();
''', '''				lv_pages_wimg(b->memory, b->size, LV_WIMG_DEFAULT);     /* (mk_gpusmmuwc2.py) */
			}
			lv_gb_release(b->memory, b->size, !busy && b->surface == NULL);  /* (mk_gpuleakstat.py) */
''')
rep('''				lv_pages_wimg(left->memory, left->size, LV_WIMG_DEFAULT);       /* (mk_gpusmmuwc2.py) */
			}
			left->memory->release();
''', '''				lv_pages_wimg(left->memory, left->size, LV_WIMG_DEFAULT);       /* (mk_gpusmmuwc2.py) */
			}
			lv_gb_release(left->memory, left->size, left->surface == NULL);  /* (mk_gpuleakstat.py) */
''')
rep('''	k->memory->release();
	k->memory = NULL;
''', '''	lv_gb_release(k->memory, k->size, true);        /* (mk_gpuleakstat.py) */
	k->memory = NULL;
''')
rep('''		b->memory = memory;
		b->kernel = (uint8_t *) memory->getBytesNoCopy();
		gGPUStat.made++;
		gGPUStat.making += mach_absolute_time() - began;
''', '''		b->memory = memory;
		b->kernel = (uint8_t *) memory->getBytesNoCopy();
		gGPUStat.made++;
		gLvGB.made += size;                     /* (mk_gpuleakstat.py) */
		gGPUStat.making += mach_absolute_time() - began;
''')
rep('''		    gGPUStat.made ? making / NSEC_PER_USEC / gGPUStat.made : 0, gGPUStat.given_again, fKeptBytes >> 20);
''', '''		    gGPUStat.made ? making / NSEC_PER_USEC / gGPUStat.made : 0, gGPUStat.given_again, fKeptBytes >> 20);
		IOLog("LVGB made %llu MB, let go %llu MB (%u buffers), %u of them (%llu MB) still held by somebody then (most %u "
		    "references), left %u, kept %llu MB\\n", gLvGB.made >> 20, gLvGB.let >> 20, gLvGB.lets, gLvGB.held,
		    gLvGB.held_bytes >> 20, gLvGB.most, fLeftCount, fKeptBytes >> 20);
''')
open(p, 'w', newline='').write(s)
print('ok')
