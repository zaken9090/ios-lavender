"""lavender: a packed 10-bit camera surface can be a GL picture (eagl.c).

In Video, Slo-mo and Time-lapse the preview comes as packed 10-bit surfaces ('p420', 'pf20'). While the mode or the
camera changes CoreAnimation hands such a surface to OpenGL ES as a picture (-attachImage:toCoreSurface:), for the
blurred snapshot it lays over the preview; that was refused ("an IOSurface of 'p420': not done", 4-6 times a
switch), so nothing covered the preview: the first frames of the new mode were seen as they came, and after a tap
on a mode of the other camera the old camera's picture stood upside down for a moment (the layer is turned at once,
the stream stops later).

The display never reads the packed memory either: each such surface names an 8-bit 4:2:0 picture of the kernel's
scaler. Now the stand-in asks the kernel for that picture (IOSurface values "lv-twin-ask" / "lv-twin", xnu
mk_twinvalue.py), turns it into BGRA (BT.709, video or full range; NEON, 6-17 ms for 1080x1920 with the Gold cores
at 1113 MHz) and fills the texture with it (4-60 ms more: a new 8 MB texture each time, as CoreAnimation asks). No
picture named, or one of another size: refused as before. Boot-arg glpacked=0: as before. The first lines say what
each took ("redwood-gl: -attachImage: texture N is packed IOSurface ...").

usage: python patch_packedattach.py EAGL_C   (after the other eagl patches in userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int full_precision = 1;''', '''static int full_precision = 1;
static int packed_on = 1;               /* lavender: boot-arg glpacked=0 - packed camera surfaces refused (patch_packedattach.py) */''')

sub('''		full_precision = strstr(arguments, "glprecision=0") == NULL;''',
    '''		full_precision = strstr(arguments, "glprecision=0") == NULL;
		packed_on = strstr(arguments, "glpacked=0") == NULL;            /* lavender: patch_packedattach.py */''')

sub('''/* (the "image" is the target, GL_TEXTURE_2D, and means the texture bound to it) */
static BOOL
my_attachImage(''', '''/*
 * lavender (patch_packedattach.py): the texture bound to GL_TEXTURE_2D gets the picture of a packed 10-bit camera
 * surface, from the 8-bit 4:2:0 picture the kernel's scaler keeps for it. false: there is none (of that size).
 */
extern IOSurfaceRef IOSurfaceLookup(uint32_t csid);
#if defined(__aarch64__)
#include <arm_neon.h>
#endif

static bool
packed_attach(GLint texture, IOSurfaceRef surface, BOOL inverted)
{
	static unsigned said;
	int32_t one = 1, id = 0;
	CFNumberRef ask = CFNumberCreate(NULL, kCFNumberSInt32Type, &one);
	CFTypeRef v;
	IOSurfaceRef twin;
	uint64_t began = now_us(), turned = 0;
	size_t w = IOSurfaceGetWidth(surface), h = IOSurfaceGetHeight(surface);
	const char *why = NULL;

	if (ask != NULL) {
		IOSurfaceSetValue(surface, CFSTR("lv-twin-ask"), ask);
		CFRelease(ask);
	}
	v = IOSurfaceCopyValue(surface, CFSTR("lv-twin"));
	if (v != NULL && CFGetTypeID(v) == CFNumberGetTypeID()) {
		CFNumberGetValue((CFNumberRef)v, kCFNumberSInt32Type, &id);
	}
	if (v != NULL) {
		CFRelease(v);
	}
	twin = id != 0 ? IOSurfaceLookup((uint32_t)id) : NULL;
	if (twin == NULL) {
		why = id == 0 ? "names no 8-bit picture" : "names a picture that is gone";
	} else if (IOSurfaceGetPlaneCount(twin) != 2 || IOSurfaceGetWidth(twin) != w || IOSurfaceGetHeight(twin) != h || w < 2 ||
	    h < 2 || w > 8192 || (w & 1) != 0) {
		why = "names a picture of another size";
	} else if (IOSurfaceLock(twin, kIOSurfaceLockReadOnly, NULL) != 0) {
		why = "names a picture that cannot be locked";
	} else {
		const uint8_t *ys = IOSurfaceGetBaseAddressOfPlane(twin, 0), *cs = IOSurfaceGetBaseAddressOfPlane(twin, 1);
		size_t yr = IOSurfaceGetBytesPerRowOfPlane(twin, 0), cr = IOSurfaceGetBytesPerRowOfPlane(twin, 1);
		bool full = IOSurfaceGetPixelFormat(twin) == 0x34323066;
		static uint8_t *kept;                   /* (one buffer for all of them: new memory cost page faults each time) */
		static size_t kept_size;
		uint8_t *out = NULL;

		if (ys != NULL && cs != NULL) {
			if (kept_size < w * h * 4) {
				free(kept);
				kept = malloc(w * h * 4);
				kept_size = kept != NULL ? w * h * 4 : 0;
			}
			out = kept;
		}

		if (out == NULL) {
			why = "names a picture with no memory";
		} else {
			/* BT.709; 4096ths */
			const int ky = full ? 4096 : 4769, y0 = full ? 0 : 16;
			const int rv = full ? 6450 : 7343, gu = full ? -767 : -873, gv = full ? -1917 : -2183, bu = full ? 7601 : 8652;
			GLint row_length = 0, alignment = 4;

			for (size_t y = 0; y < h; y++) {
				uint8_t *to = out + (size_t)(inverted ? h - 1 - y : y) * w * 4;
				const uint8_t *ry = ys + y * yr, *rc = cs + (y / 2) * cr;
				size_t x = 0;

#if defined(__aarch64__)
				/* sixteen at a time; 64ths (the sums saturate, which is the clamp at white) */
				const int16_t k6 = (int16_t)((ky + 32) >> 6), r6 = (int16_t)((rv + 32) >> 6), gu6 = (int16_t)(gu / 64),
				    gv6 = (int16_t)(gv / 64), b6 = (int16_t)((bu + 32) >> 6);
				const uint8x16_t alpha = vdupq_n_u8(255);
				const int16x8_t yo = vdupq_n_s16((int16_t)y0), mid = vdupq_n_s16(128);

				for (; x + 16 <= w; x += 16) {
					const uint8x16_t yy = vld1q_u8(ry + x);
					const uint8x8x2_t cc = vld2_u8(rc + x);
					const uint8x16_t cb = vcombine_u8(vzip1_u8(cc.val[0], cc.val[0]), vzip2_u8(cc.val[0], cc.val[0]));
					const uint8x16_t cv = vcombine_u8(vzip1_u8(cc.val[1], cc.val[1]), vzip2_u8(cc.val[1], cc.val[1]));
					uint8x16x4_t px;
					uint8x8_t half[3][2];

					for (int k = 0; k < 2; k++) {
						const int16x8_t l = vmulq_n_s16(vsubq_s16(vreinterpretq_s16_u16(vmovl_u8(k ? vget_high_u8(yy) :
						    vget_low_u8(yy))), yo), k6);
						const int16x8_t u = vsubq_s16(vreinterpretq_s16_u16(vmovl_u8(k ? vget_high_u8(cb) : vget_low_u8(cb))),
						    mid);
						const int16x8_t v = vsubq_s16(vreinterpretq_s16_u16(vmovl_u8(k ? vget_high_u8(cv) : vget_low_u8(cv))),
						    mid);

						half[0][k] = vqshrun_n_s16(vqaddq_s16(l, vmulq_n_s16(u, b6)), 6);
						half[1][k] = vqshrun_n_s16(vqaddq_s16(l, vaddq_s16(vmulq_n_s16(u, gu6), vmulq_n_s16(v, gv6))), 6);
						half[2][k] = vqshrun_n_s16(vqaddq_s16(l, vmulq_n_s16(v, r6)), 6);
					}
					px.val[0] = vcombine_u8(half[0][0], half[0][1]);
					px.val[1] = vcombine_u8(half[1][0], half[1][1]);
					px.val[2] = vcombine_u8(half[2][0], half[2][1]);
					px.val[3] = alpha;
					vst4q_u8(to + 4 * x, px);
				}
#endif
				for (; x + 1 < w; x += 2) {
					const int cb = rc[x] - 128, crr = rc[x + 1] - 128;
					const int dr = rv * crr, dg = gu * cb + gv * crr, db = bu * cb;

					for (size_t k = x; k < x + 2; k++) {
						const int l = (ry[k] - y0) * ky;
						const int r = (l + dr) >> 12, g = (l + dg) >> 12, b = (l + db) >> 12;

						to[4 * k] = (uint8_t)(b < 0 ? 0 : b > 255 ? 255 : b);
						to[4 * k + 1] = (uint8_t)(g < 0 ? 0 : g > 255 ? 255 : g);
						to[4 * k + 2] = (uint8_t)(r < 0 ? 0 : r > 255 ? 255 : r);
						to[4 * k + 3] = 255;
					}
				}
			}
			turned = now_us();
			glGetIntegerv(GL_UNPACK_ROW_LENGTH, &row_length);
			glGetIntegerv(GL_UNPACK_ALIGNMENT, &alignment);
			glPixelStorei(GL_UNPACK_ROW_LENGTH, 0);
			glPixelStorei(GL_UNPACK_ALIGNMENT, 4);
			glTexImage2D(GL_TEXTURE_2D, 0, (GLint)internal_format(GL_BGRA, GL_BGRA), (GLsizei)w, (GLsizei)h, 0, GL_BGRA,
			    GL_UNSIGNED_BYTE, out);
			glPixelStorei(GL_UNPACK_ROW_LENGTH, row_length);
			glPixelStorei(GL_UNPACK_ALIGNMENT, alignment);
		}
		IOSurfaceUnlock(twin, kIOSurfaceLockReadOnly, NULL);
	}
	if (said++ < 16) {
		if (why != NULL) {
			say("redwood-gl: -attachImage: packed IOSurface %u (%zu x %zu) %s@NL@", IOSurfaceGetID(surface), w, h, why);
		} else {
			say("redwood-gl: -attachImage: texture %d is packed IOSurface %u (%zu x %zu) from its 8-bit picture %d: %u us to turn it into BGRA, %u to "
			    "fill the texture%s@NL@", texture, IOSurfaceGetID(surface), w, h, id, (unsigned)(turned - began),
			    (unsigned)(now_us() - turned), inverted ? ", turned over" : "");
		}
	}
	if (twin != NULL) {
		CFRelease(twin);
	}
	return why == NULL;
}

/* (the "image" is the target, GL_TEXTURE_2D, and means the texture bound to it) */
static BOOL
my_attachImage('''.replace('@NL@', NL))

sub('''	pixels = IOSurfaceGetPixelFormat(surface);
	if (target != GL_TEXTURE_2D || texture == 0 || (pixels != 'BGRA' && pixels != 0) ||''',
    '''	pixels = IOSurfaceGetPixelFormat(surface);
	/* lavender (patch_packedattach.py): a packed camera surface, as its 8-bit picture */
	if (packed_on && target == GL_TEXTURE_2D && texture != 0 && (pixels == 0x70343230 || pixels == 0x70663230) &&
	    packed_attach(texture, surface, inverted)) {
		eagl_leave(e, 0x970);
		return YES;
	}
	if (target != GL_TEXTURE_2D || texture == 0 || (pixels != 'BGRA' && pixels != 0) ||''')

open(path, 'w', newline='\n').write(s)
print('ok')
