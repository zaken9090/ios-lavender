"""lavender: DIAG - lv_jpeg_hw_scan=MASK: encode k flips the k-th set bit of MASK (in turn) (patch 1513).

Run jh1218c (1512): flipping bit 0 swaps the bytes of both planes (chroma right, luma off: |dY| 6.3 vs 1.3),
bits 3/5/7 change nothing visible, bit 8 stops the block. Bits 9 and up were never really tried (the block was
stopped). Now the bits to try come from the boot-arg, so each boot tries a few until the first stop.

usage: python mk_jpegfe3.py XNU_TREE   (after mk_jpegfe2.py)
"""
import sys

J = f'{sys.argv[1]}/iokit/Kernel/arm/LavenderJpeg.cpp'
s = open(J, newline='').read()
old = '''	if (s_jhw_scan) {
		static const uint32_t try_xor[5] = { 0, 0x1, 0x8, 0x20, 0x80 };
		lv_jpeg_hw_fe_xor = try_xor[n % 5];
	}'''
new = '''	if (s_jhw_scan) {
		uint32_t bits[32], nb = 0;
		for (uint32_t b = 0; b < 32; b++) {
			if (s_jhw_scan & (1u << b)) {
				bits[nb++] = 1u << b;
			}
		}
		lv_jpeg_hw_fe_xor = (s_jhw_scan == 1 || nb == 0) ? 0 : bits[n % nb];
	}'''
assert s.count(old) == 1
open(J, 'w', newline='\n').write(s.replace(old, new))
print('ok')
