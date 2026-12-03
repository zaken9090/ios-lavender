"""lavender: a target the GPU copies into its surface's memory is named GPU-written too ("lv-gpuw") - eagl.c.

The poster gallery's previews were black (docs/METAL-PLAN.md, 2026-12-03): the render server draws the snapshots of
the posters' scenes into surfaces PosterBoard and the posters make (1125 x 2436), and the GPU copies each into the
surface's memory (target_to_surface; backboardd reads the colours there, glsnaplog=1). The process that takes the
snapshot reads it with its CPU, whose cache still holds what the surface held before (zeros): black. The kernel makes
a surface fresh for a task that locks it (xnu 1209, mk_gpuwinval.py) when the surface carries "lv-gpuw", which eagl
only gave the surfaces drawn in place (patch_gpuwrote.py); now also the ones copied, apart from the display's.

usage: python patch_snapwrote.py EAGL_C   (run by .github/workflows/userland.yml, after patch_gpuwrote.py)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''		glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)read);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
		if (IOSurfaceLock(surface, 0, NULL) == 0) {
			IOSurfaceUnlock(surface, 0, NULL);
		}
		return;
	}''', '''		/* lavender (patch_snapwrote.py): the GPU writes this memory - the kernel makes it fresh for readers */
		if (!lv_pool_surface(surface)) {
			CFTypeRef had = IOSurfaceCopyValue(surface, CFSTR("lv-gpuw"));

			if (had == NULL) {
				int32_t one = 1;
				CFNumberRef n = CFNumberCreate(NULL, kCFNumberSInt32Type, &one);

				if (n != NULL) {
					IOSurfaceSetValue(surface, CFSTR("lv-gpuw"), n);
					CFRelease(n);
				}
			} else {
				CFRelease(had);
			}
		}
		glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)read);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
		if (IOSurfaceLock(surface, 0, NULL) == 0) {
			IOSurfaceUnlock(surface, 0, NULL);
		}
		return;
	}''')
open(path, 'w', newline='\n').write(s)
print('ok')
