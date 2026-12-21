"""lavender: the ISPIF's interface commands keep each other (patch 1564).

Portrait went black or stood still from its second use on. The ISPIF's command register (0x248) has two bits an interface
(PIX0 at 0, RDI0 at 8, RDI1 at 24: 0 off at the frame boundary, 1 on at the frame boundary, 3 leave it) and an "on" waits there for
the interface's next frame. Each write put 3 in the other fields, so a command written while another one still waited took that
one back: the second rear camera's "RDI1 on" right after the main camera's "RDI0 on" left the main camera without frames (no
start of frame, the ISPIF quiet); the pixel path's "PIX0 on" right after "RDI1 on" left the second camera without them. Its first
start was slow (its tables, its buffers) and came after the main camera's first frame; later starts are quick.
Now the register is written as the stock driver does it: a copy of all the commands given since the ISPIF's reset.

usage: python mk_ispifcmd.py XNU_TREE (after mk_cam2.py and mk_vfepix.py)
"""
import sys

p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''static vm_offset_t cr_phy, cr_csid, cr_ispif, cr_mux, cr_vfe, cr_vbif, cr_smmu, cr_buf;
''', '''static vm_offset_t cr_phy, cr_csid, cr_ispif, cr_mux, cr_vfe, cr_vbif, cr_smmu, cr_buf;
/* lavender (mk_ispifcmd.py): the ISPIF's interface commands since its reset; a command keeps the ones still waiting */
static uint32_t cr_ispif_cmd = 0xffffffffu;
#define ISPIF_CMD(shift, v) do { \\
	cr_ispif_cmd = (cr_ispif_cmd & ~(3u << (shift))) | ((uint32_t)(v) << (shift)); \\
	wr(cr_ispif, 0x248, cr_ispif_cmd); \\
} while (0)
''')
sub('''	wr(cr_ispif, 0x008, 0x000f1fff);
''', '''	wr(cr_ispif, 0x008, 0x000f1fff);
	cr_ispif_cmd = 0xffffffffu;             /* (mk_ispifcmd.py) */
''')
for a, b in (('0xfffffdffu);', 'ISPIF_CMD(8, 1);'), ('0xfffffcffu);', 'ISPIF_CMD(8, 0);'),
             ('0xfffffffcu);               /* PIX0 off', 'ISPIF_CMD(0, 0);                /* PIX0 off'),
             ('0xfffffffdu);', 'ISPIF_CMD(0, 1);'),
             ('0xfcffffffu);               /* RDI1 off', 'ISPIF_CMD(24, 0);               /* RDI1 off'),
             ('0xfdffffffu);', 'ISPIF_CMD(24, 1);')):
    sub('wr(cr_ispif, 0x248, ' + a, b)
assert 'wr(cr_ispif, 0x248' not in s.replace('wr(cr_ispif, 0x248, cr_ispif_cmd)', '')
open(p, 'w', newline='\n').write(s)
print('mk_ispifcmd: ok')
