"""lavender: IOSurfaces the GPU draws into are shared only when they are the display's (eagl.c, glsharetarget).

The kernel (RedwoodGPU, xnu 1196 mk_smmusurf.py, lv_smmu_surf) decides which surfaces the GPU gets uncopied
behind the SMMU: the GPU pool's (backboardd's screen-sized surfaces, write-combined), wrapped client memory
(bit 2), kernel memory (bit 1, off by default). Before a submission that names one it cleans and invalidates
it out of this processor's cache (DC CIVAC: when its seed moved, and at least every 4 ms) - so what a CPU
wrote reaches the GPU; but nothing invalidates after the GPU has written one, so a CPU that reads it later
(the app switcher's snapshots: SpringBoard reads them) may get its cache's stale lines: black cards (sxt3,
ss3). eagl asked the kernel for every target it was given (-attachImage: surface_mirrored(), then
surface_shared()), so with bit 1 the snapshot targets went to the GPU too.

Now, boot-arg glsharetarget:
  1 (default)  a target is not shared when it is attached: it is a texture of the library's own, filled from
               the surface and read back into it by the processor (glReadPixels: the CPU writes it, so its
               readers see it), as with lv_smmu_surf=2 - until the panel shows it (IOSurfaceIsInUse, which
               only the framebuffer driver sets, from SwapEnd until the next frame replaced it): then it is one
               of the display's surfaces and gets its mirror (surface_mirrored(): the GPU copies the frame into
               the surface's memory, which only the display reads, by DMA); its ID is kept (8), so that
               CoreAnimation's next -attachImage of it (it attaches its surfaces to new textures again and
               again) shares it at once. A snapshot is never on the panel. (Run st1: counting draws per
               texture never got there, the re-attaches reset it.) The display surfaces' first frame or two
               are read back by the processor.
  0            targets never shared (every frame read back by the processor: slow; for tests)
  2            as before: shared when attached, as far as the kernel allows
Shown surfaces (-texImageIOSurface: the GPU only reads them) are shared as the kernel allows, so with
lv_smmu_surf=3 applications' kernel-memory windows are no longer copied (11 MB a change) nor summed.
With glsharewhy=N the targets kept back say "target (glsharetarget=1)"; a display surface shared later says
"redwood-gl: target ... shared now: the panel shows it".

usage: python patch_sharetarget.py EAGL_C   (after patch_vibrantcopy.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	bool sub_ok;                    /* ... refilled with glTexSubImage2D (until that fails) */
''', '''	bool sub_ok;                    /* ... refilled with glTexSubImage2D (until that fails) */
	bool share_later;               /* lavender: a target not shared yet - shared once it is a display surface (patch_sharetarget.py) */
''')
sub('''static void
preserve_frame(struct eagl *e, struct image *image)
{''', '''/*
 * lavender (patch_sharetarget.py): boot-arg glsharetarget - 1: a target is shared (its mirror) only once the
 * panel shows it (a display surface: only the display reads it); 0: never; 2: when attached, as before.
 */
static int share_targets = 1;
static uint32_t share_display_ids[8];   /* the IOSurfaces the panel has shown: shared when attached again */
static unsigned share_display_next;

static bool
share_display_known(uint32_t id)
{
	for (unsigned i = 0; i < 8 && id != 0; i++) {
		if (share_display_ids[i] == id) {
			return true;
		}
	}
	return false;
}

/*
 * At the first draw of a display frame: a target kept back that the panel is showing (IOSurfaceIsInUse: the
 * framebuffer driver marks the surface it scans out, from SwapEnd until the next one replaced it - nobody
 * else does; SweetSurface's use counts are no-ops) is one of the display's surfaces: it gets its mirror,
 * and its ID is kept so that CoreAnimation's next -attachImage of it (to another texture) shares it at once.
 */
static void
share_display_check(struct eagl *e)
{
	for (unsigned i = 0; i < e->image_count; i++) {
		struct image *image = &e->images[i];
		uint32_t id;

		if (!image->share_later || image->mirror != 0 || image->surface == NULL || !IOSurfaceIsInUse(image->surface)) {
			continue;
		}
		image->share_later = false;
		id = IOSurfaceGetID(image->surface);
		if (!share_display_known(id)) {
			share_display_ids[share_display_next++ % 8] = id;
		}
		if (surface_mirrored(e, image)) {
			say("redwood-gl: target %u (IOSurface %u, %d x %d) shared now: the panel shows it@NL@", image->texture, id,
			    image->width, image->height);
		}
	}
}

static void
preserve_frame(struct eagl *e, struct image *image)
{'''.replace('@NL@', NL))
sub('''	if (canvas_frame(e, image)) {
		e->last_display = image->texture;''', '''	if (share_targets == 1) {
		share_display_check(e);         /* lavender: patch_sharetarget.py */
	}
	if (canvas_frame(e, image)) {
		e->last_display = image->texture;''')
sub('''	began = now_us();
	if (surface_mirrored(e, image) || !surface_shared(e, image)) {
		surface_changed(e, image);              /* (what it adds up to now) */
		surface_to_texture(e, image);
	}''', '''	began = now_us();
	if (share_targets < 2 && blit_targets && !share_display_known(IOSurfaceGetID(surface))) {
		/*
		 * lavender (patch_sharetarget.py): what the GPU draws into is not shared yet - a processor that reads
		 * it would see its cache, not the GPU's pixels; the display's surfaces are, later (share_display_check()).
		 */
		image->share_later = share_targets == 1 && image->width >= 1000 && image->height >= 2000 && !image->alpha_first;
		share_why_say(image, "target (glsharetarget=1)");
		surface_changed(e, image);              /* (what it adds up to now) */
		surface_to_texture(e, image);
	} else if (surface_mirrored(e, image) || !surface_shared(e, image)) {
		surface_changed(e, image);              /* (what it adds up to now) */
		surface_to_texture(e, image);
	}''')
sub('''		share_surfaces = strstr(arguments, "glcopy=1") == NULL;
''', '''		share_surfaces = strstr(arguments, "glcopy=1") == NULL;
		if ((argument = strstr(arguments, "glsharetarget=")) != NULL) {   /* lavender: patch_sharetarget.py */
			share_targets = atoi(argument + 14);
		}
''')
open(path, 'w', newline='\n').write(s)
print('ok')
