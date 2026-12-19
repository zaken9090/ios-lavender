"""lavender: no colour in the blackest tones of a photo taken with almost no light.

At 8x of analog gain and more the noise around black is larger than the light. A sample cannot go below black, so the noise
leaves some light in all three colours, and the white balance then doubles red and blue: black turned purple. Chroma now
fades out with the brightness, from 40 of 255 (gamma-coded) down.

usage: python mk_darkchroma.py XNU_TREE (after mk_shotfast.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIspNeon.h'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''			const int16x8_t pb = vaddq_s16(vqrdmulhq_n_s16(r2, k[3]), vqrdmulhq_n_s16(b2, k[4]));
			const int16x8_t pr = vaddq_s16(vqrdmulhq_n_s16(r2, k[5]), vqrdmulhq_n_s16(b2, k[6]));
''', '''			int16x8_t pb = vaddq_s16(vqrdmulhq_n_s16(r2, k[3]), vqrdmulhq_n_s16(b2, k[4]));
			int16x8_t pr = vaddq_s16(vqrdmulhq_n_s16(r2, k[5]), vqrdmulhq_n_s16(b2, k[6]));
			if (j->hot != 0) {              /* (mk_darkchroma.py) */
				const int16x8_t f = vqshlq_n_s16(vmulq_n_s16(vminq_s16(g2, vdupq_n_s16(40)), 102), 3);
				pb = vqrdmulhq_s16(pb, f);
				pr = vqrdmulhq_s16(pr, f);
			}
''')
open(p, 'w', newline='\n').write(s)
print("ok")
