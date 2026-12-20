"""lavender: the calibration of the two back cameras (patch 1552).

iOS asks the ISP for the pair's extrinsics, the lens distortion and the optical centre (command 0x7002) before it makes a depth map.
The telephoto here is the middle half of the main camera's own picture, already free of visible distortion, and the second camera is
brought to the main's geometry before iOS gets it (patch 1553). So: no distortion, no rotation, only the baseline between the
two lenses, along the sensor's long side. lv_cam_base: the baseline in 1/8 mm (default 80).

usage: python mk_isppair.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:90])
    s = s.replace(a, b)


sub('''	case 0x10d:
		if (isp_present(a0)) {
''', '''	case 0x7002: {          /* lavender (mk_isppair.py): the lens and the pair: an 8-term polynomial, all zero */
		uint32_t base = 80;
		(void)PE_parse_boot_argn("lv_cam_base", &base, sizeof(base));
		if (isp_present(a0) && ulen >= 0x8b4 + 12 * 8) {
			isp_put32(buf, len, 0x10, 0xc306);
			/* doubles by hand: no floating point in the kernel */
			const uint64_t one = 1023ull << 52;
			const uint32_t n = base != 0 ? 31u - (uint32_t)__builtin_clz(base) : 0;
			const uint64_t t = base != 0 ? (1023ull + n - 3) << 52 | (((uint64_t)base << (52 - n)) & ((1ull << 52) - 1)) : 0;
			/* three rows of four: no rotation, millimetres along x; behind what buf holds of the command */
			const uint64_t pose[12] = { one, 0, 0, t, 0, one, 0, 0, 0, 0, one, 0 };
			(void)copyout(pose, (user_addr_t)uaddr + 0x8b4, sizeof(pose));
		}
		what = "lens distortion and extrinsics";
		break;
	}
	case 0x10d:
		if (isp_present(a0)) {
''')
sub('a0 == 2 ? "channel info: front 0x354" : "channel info: none";',
    'a0 == 2 ? "channel info: front 0x354" : isp_present(a0) ? "channel info: telephoto 0x353" : "channel info: none";')
open(p, 'w', newline='\n').write(s)
print('mk_isppair: ok')
