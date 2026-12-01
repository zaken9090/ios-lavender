"""lavender: METAL-PLAN stage 1 - the kernel installs the Metal driver bundle from the payload (patch 1227).

The userland CI builds LVMetal (the bundle's binary) and LVMetal.plist (its Info.plist); mkpayload.py puts them
in the payload as the GPU libraries are. As those go to /usr/lib (patch 1015), these two go to
/System/Library/Extensions/LVMetal.bundle/LVMetal and .../Info.plist (the folder made when missing). Metal loads
the bundle only when the IOAcceleratorES service names it (xnu 1226, boot-arg lv_metal_plugin=LVMetal).

usage: python mk_metalinstall.py XNU_TREE   (after mk_metalkeys.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/bsd/dev/topaz_fw.c'
s = open(p, newline='').read()
NL = '\\n'


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	/* lavender: root files from the payload, the old one kept once as <path>.lv-orig (xnu/src/mk_rootfiles.py) */''',
    '''	{
		/* lavender (mk_metalinstall.py, METAL-PLAN stage 1): the Metal driver bundle */
		uint32_t bsz = 0, psz = 0;
		const uint8_t *bin = lavender_fw("LVMetal", &bsz), *plist = lavender_fw("LVMetal.plist", &psz);
		if (bin != NULL && plist != NULL) {
			static const char dir[] = "/System/Library/Extensions/LVMetal.bundle";
			int md = lv_mkdirs(dir);
			int wb = lv_write("/System/Library/Extensions/LVMetal.bundle/LVMetal", bin, bsz);
			int wp = lv_write("/System/Library/Extensions/LVMetal.bundle/Info.plist", plist, psz);
			changed += wb == 0;
			printf("LVINSTALL LVMetal.bundle: dir %d, binary %d (%u bytes), Info.plist %d''' + NL + '''", md, wb, bsz, wp);
		}
	}
	/* lavender: root files from the payload, the old one kept once as <path>.lv-orig (xnu/src/mk_rootfiles.py) */''')
open(p, 'w', newline='\n').write(s)
print('ok')
