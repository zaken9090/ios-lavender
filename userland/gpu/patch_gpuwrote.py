"""lavender: eagl names the IOSurfaces it has the GPU draw into (value "lv-gpuw" = 1) - eagl.c.

A target whose frames go into the surface's own memory by the GPU (surface_mirrored: blit_targets) is
written by the GPU, not this CPU. The kernel (xnu 1209, mk_gpuwinval.py) then makes such a surface fresh
for any other task that locks it (waits for the GPU, drops that CPU's cache lines of it), so that the
app snapshots CoreAnimation renders for SpringBoard can go to the GPU as they are (lv_smmu_surf 3)
instead of being read back by glReadPixels every time (55-100 ms a frame on app open / close).
No boot-arg here: the kernel's lv_surf_inval / lv_smmu_surf decide.

usage: python patch_gpuwrote.py EAGL_C   (run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	glBindTexture(GL_TEXTURE_2D, (GLuint)bound);
	e->shared++;
	return true;
}
''', '''	glBindTexture(GL_TEXTURE_2D, (GLuint)bound);
	e->shared++;
	{
		/* lavender (patch_gpuwrote.py): the GPU writes this surface - the kernel makes it fresh for readers */
		int32_t one = 1;
		CFNumberRef n = CFNumberCreate(NULL, kCFNumberSInt32Type, &one);

		if (n != NULL) {
			IOSurfaceSetValue(surface, CFSTR("lv-gpuw"), n);
			CFRelease(n);
		}
	}
	return true;
}
''')
open(path, 'w', newline='').write(s)
print('patch_gpuwrote: ok')
