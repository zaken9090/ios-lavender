"""lavender: DIAG lv:still 0|1: the last still's picture before / after the CPP to the host. mk_cppstilldiag.py XNU_TREE"""
import sys
tree = sys.argv[1]
def patch(path, old, new):
    s = open(path, newline='').read(); assert s.count(old) == 1, (path, old[:60], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))
I = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'; U = f'{tree}/bsd/dev/sweet_usb.c'
patch(I, '''/* the CPP's buffers: at the first frame''', '''extern "C" void lv_usb_shot_raw(uint64_t pa, uint32_t w, uint32_t h, uint32_t stride);
static uint32_t s_still_w, s_still_h;
extern "C" void lv_still_send(uint32_t k);
extern "C" void
lv_still_send(uint32_t k)
{
	LOG("still %u: %ux%u", k, s_still_w, s_still_h);
	if (s_still_w != 0) {
		lv_usb_shot_raw(s_cpp_pa[k & 1], s_still_w, s_still_h * 3 / 2, s_still_w);
	}
}

/* the CPP's buffers: at the first frame''')
patch(I, '''	t1 = mach_absolute_time();
	const uint32_t W = yp->width''', '''	t1 = mach_absolute_time();
	s_still_w = w;
	s_still_h = h;
	const uint32_t W = yp->width''')
patch(U, '''	} else if (strncmp(cmd, "lv:camraw", 9) == 0) {''', '''	} else if (strncmp(cmd, "lv:still ", 9) == 0) {
		extern void lv_still_send(uint32_t k);          /* DIAG */
		lv_still_send(cmd[9] == '1');
	} else if (strncmp(cmd, "lv:camraw", 9) == 0) {''')
print("ok")
