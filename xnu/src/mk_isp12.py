"""lavender: H10ISP pool ids (patch 1399).

H10ISP never handed over the primary scaler's 420v buffers: its pool id comes from the camera config (+0x10 of the
config, 0x106 reply +0x20) and the metadata pool's from the channel info (0x10d +0x64); both were 0, and the frame
receiver refuses a second pool with an id it has (0xe00002e2, only in the H10ISP stdout log). The config's pool id
is 1 now; the channel info also gives the metadata buffer size (+0x68: width = (v >> 4) + 1, 0x3ff0 -> 1024).

usage: python mk_isp12.py XNU_TREE   (after mk_isp11.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''	isp_put16(b, len, at + 0xe, 0x0100);            /* 1 fps min */
''', '''	isp_put16(b, len, at + 0xe, 0x0100);            /* 1 fps min */
	isp_put32(b, len, at + 0x10, 1);                /* (mk_isp12.py) primary scaler pool id: not the metadata's 0 */
''')
sub('''			isp_put32(buf, len, 0xf4, 2);
''', '''			isp_put32(buf, len, 0xf4, 2);
			/* (mk_isp12.py) metadata pool: id 0 (+0x64), buffer size -> width (v >> 4) + 1 = 1024 */
			isp_put32(buf, len, 0x64, 0);
			isp_put32(buf, len, 0x68, 0x3ff0);
''')
open(path, 'w', newline='\n').write(s)
print('mk_isp12: ok')
