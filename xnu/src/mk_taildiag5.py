"""lavender DIAG: which bytes of a plane's last rows the CPP writes (removed afterwards)"""
import sys
p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''			/* no line of it in the caches, else it would land on the new picture */
''', '''			for (uint32_t r = 1; s_cpp_frames % 100 == 50 && r <= 4; r++) {
				memset(va + yp->offset + (uint64_t)(sh - r) * yp->bytesPerRow, 0xa5, sw);
				memset(va + cp->offset + (uint64_t)(sh / 2 - r) * cp->bytesPerRow, 0xa5, sw);
			}
			/* no line of it in the caches, else it would land on the new picture */
''')
sub('''		} else {
			isp_cpp_tail(va + yp->offset''', '''		} else {
			static uint32_t told;
			for (uint32_t r = 1; s_cpp_frames % 100 == 51 && told < 64 && r <= 4; r++) {
				for (uint32_t q = 0; q < 2; q++) {
					const uint8_t *l = va + (q ? cp->offset + (uint64_t)(sh / 2 - r) * cp->bytesPerRow :
					    yp->offset + (uint64_t)(sh - r) * yp->bytesPerRow);
					uint32_t c = 0, a = 0, b = 0;
					for (uint32_t x = 0; x < sw; x++) {
						if (l[x] == 0xa5) {
							a = c == 0 ? x : a;
							b = x;
							c++;
						}
					}
					told++;
					LOG("LVT5 %ux%u %s row -%u: %u bytes left (%u-%u)", sw, sh, q ? "chroma" : "luma", r, c, a, b);
				}
			}
			isp_cpp_tail(va + yp->offset''')
open(p, 'w', newline='\n').write(s)
