"""lavender: the last 128 bytes the camera post processor (CPP) leaves out.

The CPP's write engine never writes the end of a plane's last row: 128 bytes there keep what the buffer held before. In the chroma
plane that is 64 pairs of a foreign colour, in the picture's bottom right corner. The Live Photo movie's stabiliser spreads them
over its last rows, and the photo viewer, which plays that movie when a photo comes up, left a green line at the photo's edge.

Each plane's last 128 bytes are taken from the row above once the CPP is done (all its users: the live frame, the still, the
tiles of a 12 megapixel photo).

boot-arg: lv_cpp_tail=0: as before.

usage: python mk_cpptail.py XNU_TREE (after mk_m2sinplace.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''/*
 * lavender (mk_cppstill.py): the picture of a still, w x h in the first buffer''', '''/* lavender (mk_cpptail.py): the CPP leaves out the last 128 bytes of a plane: they come from the row above */
static void
isp_cpp_tail(uint8_t *y, uint32_t ybpr, uint8_t *c, uint32_t cbpr, uint32_t w, uint32_t h)
{
	static int on = -1;
	if (on < 0) {
		on = 1;
		PE_parse_boot_argn("lv_cpp_tail", &on, sizeof(on));
	}
	if (on == 0 || w < 128 || h < 4) {
		return;
	}
	uint8_t *const yl = y + (uint64_t)(h - 1) * ybpr + w - 128, *const cl = c + (uint64_t)(h / 2 - 1) * cbpr + w - 128;
	memcpy(yl, yl - ybpr, 128);
	memcpy(cl, cl - cbpr, 128);
	sweet_dcache_flush((vm_offset_t)yl, 128);
	sweet_dcache_flush((vm_offset_t)cl, 128);
}

/*
 * lavender (mk_cppstill.py): the picture of a still, w x h in the first buffer''')
sub('''		sweet_dcache_flush((vm_offset_t)p, n * 3 / 2);
	}
	t1 = mach_absolute_time();
''', '''		sweet_dcache_flush((vm_offset_t)p, n * 3 / 2);
		isp_cpp_tail((uint8_t *)(uintptr_t)p, w, (uint8_t *)(uintptr_t)p + n, w, w, h);
	}
	t1 = mach_absolute_time();
''')
sub('''		good++;
		sweet_dcache_flush((vm_offset_t)out, n * 3 / 2);
''', '''		good++;
		sweet_dcache_flush((vm_offset_t)out, n * 3 / 2);
		isp_cpp_tail((uint8_t *)(uintptr_t)out, tw, (uint8_t *)(uintptr_t)out + n, tw, tw, th);
''')
sub('''			sweet_dcache_flush((vm_offset_t)py, sw * sh * 3 / 2);
		}
''', '''			sweet_dcache_flush((vm_offset_t)py, sw * sh * 3 / 2);
			isp_cpp_tail((uint8_t *)(uintptr_t)py, sw, (uint8_t *)(uintptr_t)pc, sw, sw, sh);
		} else {
			isp_cpp_tail(va + yp->offset, yp->bytesPerRow, va + cp->offset, cp->bytesPerRow, sw, sh);
		}
''')
open(p, 'w', newline='\n').write(s)
