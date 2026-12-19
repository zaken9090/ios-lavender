"""lavender: the raw output of the camera stays inside its buffer.

VFE0's write master 0 had a start address only. When the sensor changes its mode, the frame in between can be longer than the
buffer, and the rest went on into whatever lay behind: the pool that also holds the page tables of the MMSS SMMU (seen as
a table entry full of packed raw samples, a fault of Venus and a dead camera), Venus' queues and the audio DSP's buffers.
The end address is set with every start address now, as for the preview's outputs.

usage: python mk_rdiend.py XNU_TREE (after mk_smmufault.py)
"""
import re
import sys

p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''static volatile uint32_t cr_latest = ~0u, cr_hold = ~0u;
''', '''static volatile uint32_t cr_latest = ~0u, cr_hold = ~0u;

/* lavender (mk_rdiend.py): where the raw output writes (ping = pong), and where it has to end */
static void
cam_wm0_addr(uint64_t pa, uint32_t size)
{
	wr(cr_vfe, 0x0a4, (uint32_t)pa);
	wr(cr_vfe, 0x0a8, (uint32_t)pa + size);
	wr(cr_vfe, 0x0ac, (uint32_t)pa);
	wr(cr_vfe, 0x0b0, (uint32_t)pa + size);
}
''')
sub('''static void
cam_wm0(uint64_t pa)
{
	wr(cr_vfe, 0x0a4, (uint32_t)pa);
	wr(cr_vfe, 0x0ac, (uint32_t)pa);
''', '''static void
cam_wm0(uint64_t pa, uint32_t size)
{
	cam_wm0_addr(pa, size);
''')
sub('		cam_wm0(pa);\n', '		cam_wm0(pa, sh_stride * sh_h);\n')
sub('	cam_wm0(back);\n', '	cam_wm0(back, RDI_STRIDE * RDI_H);\n')
s, n = re.subn(r'wr\(cr_vfe, 0x0a4, \(uint32_t\)(cr_buf_pa|cr_bufs_pa\[bprog\])\);\n\t+wr\(cr_vfe, 0x0ac, \(uint32_t\)\1\);',
               r'cam_wm0_addr(\1, RDI_STRIDE * RDI_H);', s)
assert n == 3, n
open(p, 'w', newline='\n').write(s)
print("ok")
