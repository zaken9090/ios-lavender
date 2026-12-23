"""lavender DIAG: every Nth frame tick of the camera is late (lv_isp_late=N, a test of patches 1595 and 1596).

A late tick arms the next one "now", so that one starts on another thread of the thread-call pool: the case in which the
CPP's owner (a thread, before 1596) was wrong. With lv_cpp_owner=0 lv_isp_solo=0 this is the kernel before the two
patches; Slo-mo after Panorama's pipeline ran must then hang and restart, and with the defaults it must not.

usage: python mk_ticklate.py XNU_TREE
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()
a = '''	isp_arm();
}

/*
 * lavender (mk_ticksolo.py): one frame tick at a time.'''
assert s.count(a) == 1
s = s.replace(a, '''	{                                       /* lavender DIAG (mk_ticklate.py) */
		static uint32_t late, parsed, n;
		if (!parsed) {
			parsed = 1;
			(void)PE_parse_boot_argn("lv_isp_late", &late, sizeof(late));
		}
		if (late != 0 && ++n % late == 0) {
			IOSleep(25);
		}
	}
	isp_arm();
}

/*
 * lavender (mk_ticksolo.py): one frame tick at a time.''')
open(p, 'w', newline='\n').write(s)
print('ok')
