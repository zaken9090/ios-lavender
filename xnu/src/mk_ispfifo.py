r"""lavender: the ISP uses its buffers in the order they were given (patch 1412).

The buffers H10ISP hands over (sel 6) sat in an unordered array: a frame took the first image and the first
metadata buffer it found, and the hole was filled with the last entry, so a buffer that had come back a moment ago
was often the very next one written. H10ISP gives a buffer back before every reader of it is done (the metadata
dictionary of a frame is built later, on another thread): a Live Photo frame got the time of its own frame and the
motion samples of a later one. The firmware goes through its buffers in order; so does the queue now.

usage: python mk_ispfifo.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()
old = '''		/* both leave the queue (H10ISP sends them again in a new sel 6) */
		int hi = img > md ? img : md, lo = img > md ? md : img;
		s_isp_buf[hi] = s_isp_buf[--s_isp_nbuf];
		s_isp_buf[lo] = s_isp_buf[--s_isp_nbuf];
'''
new = '''		/* both leave the queue (H10ISP sends them again in a new sel 6); lavender (mk_ispfifo.py): the others keep
		 * their order, so the oldest buffer is written next and one that just came back is left alone the longest */
		int hi = img > md ? img : md, lo = img > md ? md : img;
		for (uint32_t i = (uint32_t)hi; i + 1 < s_isp_nbuf; i++) {
			s_isp_buf[i] = s_isp_buf[i + 1];
		}
		s_isp_nbuf--;
		for (uint32_t i = (uint32_t)lo; i + 1 < s_isp_nbuf; i++) {
			s_isp_buf[i] = s_isp_buf[i + 1];
		}
		s_isp_nbuf--;
'''
assert s.count(old) == 1, s.count(old)
s = s.replace(old, new)
open(path, 'w', newline='\n').write(s)
print('mk_ispfifo: ok')
