"""lavender: METAL-PLAN stage 3 - the kernel installs LVMetal's shader cache from the payload (patch 1228).

tools/metalcache.py makes the cache on the host from the iOS root's metallibs (Apple's: the cache stays local and
goes only into the payload, as LVMetal.cache next to the userland CI's files). Installed with the bundle (xnu 1227)
as /System/Library/Extensions/LVMetal.bundle/shaders.lvmc, read by LVMetalGPU.m.

usage: python mk_metalcache.py XNU_TREE   (after mk_metalinstall.py)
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


sub('''			printf("LVINSTALL LVMetal.bundle: dir %d, binary %d (%u bytes), Info.plist %d''' + NL + '''", md, wb, bsz, wp);
		}''', '''			printf("LVINSTALL LVMetal.bundle: dir %d, binary %d (%u bytes), Info.plist %d''' + NL + '''", md, wb, bsz, wp);
			/* lavender (mk_metalcache.py, METAL-PLAN stage 3): the shader cache, when the payload has one */
			uint32_t csz = 0;
			const uint8_t *c = lavender_fw("LVMetal.cache", &csz);
			if (c != NULL) {
				int wc = lv_write("/System/Library/Extensions/LVMetal.bundle/shaders.lvmc", c, csz);
				printf("LVINSTALL LVMetal.bundle: shader cache %d (%u bytes)''' + NL + '''", wc, csz);
			}
		}''')
open(p, 'w', newline='\n').write(s)
print('ok')
