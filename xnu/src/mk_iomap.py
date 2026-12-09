"""lavender: room for the drivers' register mappings (patch 1346).

ml_io_map() takes its addresses from a submap of 8 MB (IO_MAP_SIZE), and a mapping is permanent. Apple's own
drivers map through IOKit; ours all come here (GPU, modem and WLAN blocks, LPASS, Venus, the display...),
and by the end of the boot the 8 MB are nearly used: a few more 16 KiB mappings at run time (boot sd1: the
Silver clock register, mapped again at each step; "lv:peek" maps at each call too) ended in the panic
"kmem_alloc(io_submap, 16384): failed with 3". Address space only, no memory: 64 MB.

usage: python mk_iomap.py XNU_TREE   (after mk_silverdvfs.py)
"""
import sys

tree = sys.argv[1]

p = f'{tree}/osfmk/arm/io_map.c'
s = open(p, newline='').read()
old = '#define IO_MAP_SIZE            (8ul << 20)'
assert s.count(old) == 1
s = s.replace(old, '''#if defined(SWEET)
#define IO_MAP_SIZE            (64ul << 20)     /* lavender (mk_iomap.py): all our drivers map here */
#else
#define IO_MAP_SIZE            (8ul << 20)
#endif''')
open(p, 'w', newline='\n').write(s)
print('mk_iomap: ok')
