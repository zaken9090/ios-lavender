r"""lavender: the contrast AF at 30 looks a second whatever the frame rate (patch 1456).

mk_af.py's AF counts frames: 2 per lens position, 8 of a changed scene before it scans again. With Slo-mo at 60
frames/s (1455) that is half the time - the lens had not settled when its sharpness was taken, and the noisier
short-exposure frames looked like a changed scene - so the AF scanned again and again and the Slo-mo preview was
out of focus (runs vc1215f, vn1215a), while a fixed lens at the code it found was sharp (run af1215b). Now the AF
looks at every (fps / 30)-th frame only: at 60 or 120 frames/s it works as it does at 30.

usage: python mk_afrate.py XNU_TREE
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()
old = '''				isp_af_frame((uint32_t)mean);   /* (mk_af.py) */'''
new = '''				/* (mk_af.py); lavender (mk_afrate.py): at 30 looks a second whatever the frame rate */
				const uint32_t afdiv = s_isp_fps > 30 ? s_isp_fps / 30 : 1;
				if (fno % afdiv == 0) {
					isp_af_frame((uint32_t)mean);
				}'''
assert s.count(old) == 1
s = s.replace(old, new)
open(p, 'w', newline='').write(s)
print('ok')
