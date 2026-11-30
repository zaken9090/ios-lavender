"""lavender: glsumwho=1 (diagnostic, default off) - name the surfaces whose sum changed while their IOSurface seed
did not (the only changes the sums exist for: run pg1, 0-2 a second on the home screen; glsumoff=1, a since removed
diagnostic, showed the sums cost ~2 fps, su1-su4). Line: "redwood-gl: sumwho: surface ID WxH FMT target/wrapped/painted quiet-before N
seed S" (the first 300).

usage: python patch_sumwho.py EAGL_C   (after patch_gpuwrote.py)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int sum_stat;                    /* lavender: boot-arg glsumstat=1 (patch_sumstat.py) */
''', '''static int sum_stat;                    /* lavender: boot-arg glsumstat=1 (patch_sumstat.py) */
static int sum_who;                     /* lavender: boot-arg glsumwho=1 (patch_sumwho.py, diagnostic) */
''')
sub('''	if (!sum_stat) {
		return surface_changed_do(e, image);
	}''', r'''	if (sum_who) {
		static unsigned told_who;
		unsigned quiet = image->quiet, looked = image->looked;
		bool ch = surface_changed_do(e, image);
		/* (a first look always differs from the empty sum: only surfaces looked at before count) */
		if (ch && looked != 0 && told_who < 300 && IOSurfaceGetSeed(image->surface) == image->seed) {
			uint32_t f = (uint32_t)IOSurfaceGetPixelFormat(image->surface);
			told_who++;
			say("redwood-gl: sumwho: surface %u %ux%u fmt %c%c%c%c (%#x) target %d wrapped %d painted %d quiet-before %u seed %u frame %u\n",
			    IOSurfaceGetID(image->surface), (unsigned)image->width, (unsigned)image->height,
			    (char)(f >> 24), (char)(f >> 16), (char)(f >> 8), (char)f, f, image->target, image->wrapped,
			    image->painted, quiet, image->seed, (unsigned)e->frames);
		}
		if (!sum_stat) {
			return ch;
		}
	}
	if (!sum_stat) {
		return surface_changed_do(e, image);
	}''')
sub('''		sum_stat = strstr(arguments, "glsumstat=1") != NULL;        /* lavender: patch_sumstat.py */
''', '''		sum_stat = strstr(arguments, "glsumstat=1") != NULL;        /* lavender: patch_sumstat.py */
		sum_who = strstr(arguments, "glsumwho=1") != NULL;          /* lavender: patch_sumwho.py */
''')
open(path, 'w', newline='\n').write(s)
print('ok')
