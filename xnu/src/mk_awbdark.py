"""lavender: the white balance of a very dark picture.

The balance took the samples whose green is well above black. With almost no light those are the few where the noise of green
went up, and the average of them has too little red and blue: the picture turned purple. When fewer than one cell in 16 is
bright enough, the whole picture's mean colour is taken, without clipping the noise below black, which averages out.

usage: python mk_awbdark.py XNU_TREE (after mk_afhunt.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('static uint32_t s_awb_r[2] = {', '''static int64_t s_dark[4];              /* lavender (mk_awbdark.py): R, G, B above black over all cells of a hardware frame, cells */
static uint32_t s_awb_r[2] = {''')
sub('''	if (!s_vfe_lazy) {
	for (uint32_t ry = ry0;''', '''	if (!s_vfe_lazy) {
	int64_t dr0 = 0, dg0 = 0, db0 = 0;      /* (mk_awbdark.py) */
	for (uint32_t ry = ry0;''')
sub('''			gsum += (uint32_t)(G > 64 ? G - 64 : 0);
			gn++;
			if (G > 96''', '''			gsum += (uint32_t)(G > 64 ? G - 64 : 0);
			gn++;
			dr0 += R - 64;
			dg0 += G - 64;
			db0 += B - 64;
			if (G > 96''')
sub('''	/* luma (without the video range's foot) and the AF window's sharpness from the picture */
''', '''	s_dark[0] = dr0;
	s_dark[1] = dg0;
	s_dark[2] = db0;
	s_dark[3] = (int64_t)gn;
	/* luma (without the video range's foot) and the AF window's sharpness from the picture */
''')
sub('''	if (learn && s_cam_awb && awn >= 256) {
		awb_grey = ann * 50 >= awn && ann >= 64;
		uint64_t sr = awb_grey ? anr : awr, sg = awb_grey ? ang : awg, sb = awb_grey ? anb : awb;
''', '''	/* (mk_awbdark.py) (a cell counts 16 here) */
	const bool dark = hw && s_dark[3] != 0 && (int64_t)awn < s_dark[3] && s_dark[0] > s_dark[3] && s_dark[1] > s_dark[3] && s_dark[2] > s_dark[3] / 2;
	if (learn && s_cam_awb && (dark || (awn >= 256 && (!hw || (int64_t)awn >= s_dark[3])))) {
		awb_grey = !dark && ann * 50 >= awn && ann >= 64;
		uint64_t sr = awb_grey ? anr : awr, sg = awb_grey ? ang : awg, sb = awb_grey ? anb : awb;
		if (dark) {
			sr = (uint64_t)s_dark[0];
			sg = (uint64_t)s_dark[1];
			sb = (uint64_t)s_dark[2];
		}
''')
sub('awb_grey ? "grey cells" : "grey world"', 'dark ? "whole picture, dark" : awb_grey ? "grey cells" : "grey world"')
open(p, 'w', newline='\n').write(s)
print("ok")
