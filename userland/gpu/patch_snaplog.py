"""lavender: boot-arg glsnaplog=1 logs every surface CoreAnimation attaches and every target copied to memory - eagl.c.

Diagnostic for the poster gallery's black previews (docs/METAL-PLAN.md, 2026-12-03): the render server takes the
snapshots of the posters' scenes; this shows which surfaces it draws them into and whether their memory gets the
picture (target_to_surface). Off by default; the attach log otherwise stops after 24 lines.

usage: python patch_snaplog.py EAGL_C   (run by .github/workflows/userland.yml, after patch_sumevery.py)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static unsigned sum_every = 30;         /* lavender: boot-arg glsumevery=N (patch_sumevery.py): frames between sums */
''', '''static unsigned sum_every = 30;         /* lavender: boot-arg glsumevery=N (patch_sumevery.py): frames between sums */
static int snap_log;                    /* lavender: boot-arg glsnaplog=1 (patch_snaplog.py, diagnostic) */
''')
sub('''		if ((argument = strstr(arguments, "glsumevery=")) != NULL) {     /* lavender: patch_sumevery.py */
''', '''		snap_log = strstr(arguments, "glsnaplog=1") != NULL;            /* lavender: patch_snaplog.py */
		if ((argument = strstr(arguments, "glsumevery=")) != NULL) {     /* lavender: patch_sumevery.py */
''')
sub('''	image->drawn = false;
	if (image->mirror != 0) {
		GLint read = 0, draw = 0;
''', '''	image->drawn = false;
	if (snap_log) {
		static unsigned told;

		if (told++ < 400) {
			say("redwood-gl: snap: target IOSurface %u (%d x %d) to its memory%s\\n", IOSurfaceGetID(surface),
			    image->width, image->height, image->mirror != 0 ? " (GPU copy)" : " (read back)");
		}
	}
	if (image->mirror != 0) {
		GLint read = 0, draw = 0;
''')
sub('''		glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)read);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
		if (IOSurfaceLock(surface, 0, NULL) == 0) {
			IOSurfaceUnlock(surface, 0, NULL);
		}
		return;
	}
	if (image->shared) {''', '''		glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)read);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
		if (snap_log && image->width >= 1000 && !lv_pool_surface(surface)) {
			/* what the surface's memory holds after the copy (the GPU waited for): 8 x 8 samples */
			static unsigned sampled;
			unsigned colour = 0, opaque = 0;
			uint32_t first = 0;

			if (sampled++ < 60) {
				glFinish();
				if (IOSurfaceLock(surface, kIOSurfaceLockReadOnly, NULL) == 0) {
					const uint8_t *mem = IOSurfaceGetBaseAddress(surface);

					for (int k = 0; k < 64 && mem != NULL; k++) {
						uint32_t px;

						memcpy(&px, mem + (size_t)(image->height * (2 * (k / 8) + 1) / 16) * row +
						    (size_t)(image->width * (2 * (k % 8) + 1) / 16) * 4, 4);
						colour += (px & 0xffffff) != 0;
						opaque += (px >> 24) != 0;
						first = first != 0 ? first : px;
					}
					IOSurfaceUnlock(surface, kIOSurfaceLockReadOnly, NULL);
				}
				say("redwood-gl: snap: IOSurface %u after the copy: %u of 64 samples with colour, %u opaque (%08x)\\n",
				    IOSurfaceGetID(surface), colour, opaque, first);
			}
		}
		if (IOSurfaceLock(surface, 0, NULL) == 0) {
			IOSurfaceUnlock(surface, 0, NULL);
		}
		return;
	}
	if (image->shared) {''')
sub('''	if (attached++ < 24) {
		say("redwood-gl: -attachImage: texture %d is IOSurface %u''', '''	if (attached++ < 24 || snap_log) {
		say("redwood-gl: -attachImage: texture %d is IOSurface %u''')
# (and every compressed upload: its format, size, the GL error after it - ASTC for the gallery and the app switcher)
sub('''	glCompressedTexImage2D(target, level, internal, width, height, border, size, data);
	EAGL_LEAVE(e, 0xbe8);''', '''	glCompressedTexImage2D(target, level, internal, width, height, border, size, data);
	if (snap_log) {
		static unsigned told;
		GLenum err = glGetError();

		if (told++ < 80) {
			say("redwood-gl: snap: glCompressedTexImage2D %#x level %d %d x %d, %d bytes: error %#x\\n", internal, level,
			    width, height, size, err);
		}
		/* the blocks of ASTC 4x4: void-extent LDR / HDR, single-partition colour endpoint modes (HDR ones: 2 3 7 11 14 15
		 * decode to the error colour, magenta, in an LDR decoder) - the switcher's tinted snapshot cards */
		if (internal == 0x93b0 && data != NULL && width >= 128 && told <= 80) {
			const unsigned char *bk = data;
			unsigned n = (unsigned)size / 16, vl = 0, vh = 0, multi = 0, cem[16] = { 0 };
			unsigned shown = 0;
			char col[160] = "";

			for (unsigned i = 0; i < n; i++, bk += 16) {
				unsigned lo = bk[0] | bk[1] << 8 | bk[2] << 16;

				if ((lo & 0x1ff) == 0x1fc) {
					if (lo & 0x200) {
						vh++;
					} else {
						vl++;
						if (shown < 4 && i % 97 == 0) {
							size_t l = strlen(col);
							snprintf(col + l, sizeof(col) - l, " %02x%02x%02x%02x", bk[9], bk[11], bk[13], bk[15]);
							shown++;
						}
					}
				} else if (((lo >> 11) & 3) != 0) {
					multi++;
				} else {
					cem[(lo >> 13) & 15]++;
				}
			}
			say("redwood-gl: snap: astc %d x %d: %u blocks, void ldr %u hdr %u, multi %u, cem0-15 %u %u %u %u %u %u %u %u %u %u %u %u "
			    "%u %u %u %u, void colours (rgba)%s\\n", width, height, n, vl, vh, multi, cem[0], cem[1], cem[2], cem[3], cem[4],
			    cem[5], cem[6], cem[7], cem[8], cem[9], cem[10], cem[11], cem[12], cem[13], cem[14], cem[15], col);
		}
	}
	EAGL_LEAVE(e, 0xbe8);''')
open(path, 'w', newline='\n').write(s)
print('ok')
