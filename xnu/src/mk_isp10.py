"""lavender: H10ISP channel info with the output alignments (patch 1397).

The camera session failed at H10ISP's SetVideoOutputConfigurations (-12780, before any ISP op): it checks the
primary scaler's width against the channel info's width alignment (+0xf4 of the 0x10d reply) and a crop width
against the crop alignment (+0xf0), with a remainder; with 0 there every width failed. Both are 2 now (any even
size passes).

usage: python mk_isp10.py XNU_TREE   (after mk_isp9.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()
old = '''			isp_put32(buf, len, 0x60, isp_ncfg(a0));
		}'''
new = '''			isp_put32(buf, len, 0x60, isp_ncfg(a0));
			/* (mk_isp10.py) crop width / output width alignments: SetVideoOutputConfigurations divides by them */
			isp_put32(buf, len, 0xf0, 2);
			isp_put32(buf, len, 0xf4, 2);
		}'''
assert s.count(old) == 1, s.count(old)
s = s.replace(old, new)
open(path, 'w', newline='\n').write(s)
print('mk_isp10: ok')
