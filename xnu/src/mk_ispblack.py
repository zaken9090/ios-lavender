"""lavender: a frame without a picture is black, not the moving test pattern (patch 1566).

When a frame had no picture of the sensor's yet (the first ones after a mode change, the telephoto's before the main camera's
first frame, a fill that failed) the ISP sent its test pattern: luma bands that move every frame. The user saw them as stripes for
up to half a second at each switch of mode. A camera that has no picture yet gives a dark one; iOS shows its blur over that.
lv_isp_pattern=1: the pattern again (for tests).

usage: python mk_ispblack.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''/* a moving pattern: luma bands that move every frame, chroma bands (one memset per row: cheap at 4032x3024) */
static void
isp_fill_pattern(SweetSurface *s, uint32_t fno)
{''', '''/* a moving pattern: luma bands that move every frame, chroma bands (one memset per row: cheap at 4032x3024);
 * lavender (mk_ispblack.py): black unless lv_isp_pattern=1 */
static void
isp_fill_pattern(SweetSurface *s, uint32_t fno)
{
	static int pat = -1;
	if (pat < 0) {
		pat = 0;
		PE_parse_boot_argn("lv_isp_pattern", &pat, sizeof(pat));
	}''')
sub('''		memset(va + y->offset + (uint64_t)r * y->bytesPerRow, (int)(16 + ((r + fno * 16) % 256) * 219 / 255),
		    yb < y->bytesPerRow ? yb : y->bytesPerRow);''', '''		memset(va + y->offset + (uint64_t)r * y->bytesPerRow, pat ? (int)(16 + ((r + fno * 16) % 256) * 219 / 255) :
		    s->pixelFormat == 0x34323066u ? 0 : 16, yb < y->bytesPerRow ? yb : y->bytesPerRow);       /* ('420f': full range) */''')
sub('''		memset(va + c->offset + (uint64_t)r * c->bytesPerRow, (int)(64 + (r * 128) / (c->height ? c->height : 1)),''',
    '''		memset(va + c->offset + (uint64_t)r * c->bytesPerRow, pat ? (int)(64 + (r * 128) / (c->height ? c->height : 1)) : 128,''')
open(p, 'w', newline='\n').write(s)
print('mk_ispblack: ok')
