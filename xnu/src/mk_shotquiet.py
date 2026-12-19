"""lavender: the sensor is really off before the raw output gets the preview's buffer back.

After a 12 megapixel photo the sensor is stopped, its last frame waited for, and the raw output given the 4 MB buffer of the
preview. The wait ended at the first moment without data plus 2 ms, but the pause between two 12 megapixel frames is 2.2 ms: a
stop sent in that pause let one more frame through now and then (one photo in about ten), 15 MB of it into the 4 MB buffer.
What lay behind was overwritten: the page tables of the MMSS SMMU (a table entry full of packed raw samples, a fault of
Venus, then no video, JPEG or photo until the next boot), Venus' queues, buffers of the audio DSP.

The stream counts as stopped once no data came for 8 ms without a break. (The write master has registers for an end address;
with a frame based output they change nothing.)

usage: python mk_shotquiet.py XNU_TREE (after mk_smmufault.py)
"""
import sys

p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''	for (uint32_t t = 0; t < ms && (rd(cr_ispif, 0x2d0) & 0xf) != 0xf; t++) {
		IOSleep(1);
	}
	IOSleep(2);
''', '''	/* (mk_shotquiet.py) longer than the pause between two frames; a start of frame in between counts as data */
	wr(cr_vfe, 0x068, 1u << 29);
	wr(cr_vfe, 0x058, 1);
	for (uint32_t t = 0, idle = 0; t < ms + 8 && idle < 8; t++) {
		IOSleep(1);
		const uint32_t s1 = rd(cr_vfe, 0x070) & (1u << 29);
		idle = (rd(cr_ispif, 0x2d0) & 0xf) == 0xf && s1 == 0 ? idle + 1 : 0;
		if (s1 != 0) {
			wr(cr_vfe, 0x068, s1);
			wr(cr_vfe, 0x058, 1);
		}
	}
''')
open(p, 'w', newline='\n').write(s)
print("ok")
