"""lavender: the first frame after a change of the sensor's mode goes to its own buffer.

A register update gives the raw output's write master a new address from the second start of frame on; with the sensor
stopped in between, the first frame of the 12 megapixel mode still went to the preview's buffer: 15 MB into 4 MB, at every
photo ("lost 1" in the log). Three of the four buffers have GPU memory behind them, the fourth the pool with the page tables of
the MMSS SMMU, Venus' queues and the audio DSP's buffers: seen as a table entry full of packed raw samples, a fault of
Venus, then no video, JPEG or photo until the next boot. Going back, the preview's first frame went into the photo.

The write master takes the address at once now (its reload command), as at the start of a session. The photo's first frame is
there one frame earlier.

usage: python mk_shotreload.py XNU_TREE (after mk_smmufault.py)
"""
import sys

p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
old = '''	wr(cr_vfe, 0x0a4, (uint32_t)pa);
	wr(cr_vfe, 0x0ac, (uint32_t)pa);
	wr(cr_vfe, 0x4ac, 2);
}
'''
assert s.count(old) == 1
s = s.replace(old, '''	wr(cr_vfe, 0x0a4, (uint32_t)pa);
	wr(cr_vfe, 0x0ac, (uint32_t)pa);
	wr(cr_vfe, 0x080, 1);                   /* (mk_shotreload.py) at once: the stream is off */
	wr(cr_vfe, 0x4ac, 2);
}
''')
open(p, 'w', newline='\n').write(s)
print("ok")
