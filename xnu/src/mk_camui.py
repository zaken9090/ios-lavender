"""lavender: the camera's mode dial follows the finger - the kernel's part (patch 1594).

iOS 16's Camera changes one mode a swipe; userland/camera/lvcamui.m (liblv-camui.dylib) gives its dial a pan, so one drag
crosses the whole dial and ends in one mode change. The kernel installs the library from the payload next to the others
(/usr/lib) and starts Camera with it inserted (kern.exec_inject: "; /usr/lib/liblv-camui.dylib Camera") - only when the
payload brings the library, as a program is not started with a library that is not there. lv_cam_dial=0: not inserted.

usage: python mk_camui.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def edit(rel, pairs):
    p = f'{tree}/{rel}'
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (rel, s.count(a), a[:70])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


edit('bsd/dev/topaz_fw.c', [(
    '''	static const char *const libs[] = { "libOSMesa.8.dylib", "libtopaz-gl.dylib", "libtopaz-inject.dylib" };''',
    '''	static const char *const libs[] = { "libOSMesa.8.dylib", "libtopaz-gl.dylib", "libtopaz-inject.dylib",
		                            "liblv-camui.dylib" };      /* lavender (mk_camui.py) */''')])

edit('bsd/kern/kern_exec.c', [(
    '''		}
		exec_inject_loaded = 1;
''',
    '''		}
		{
			/* lavender (mk_camui.py): the camera's mode dial follows the finger (userland/camera/lvcamui.m) */
			extern const uint8_t *lavender_fw(const char *name, uint32_t *size);
			uint32_t dial = 1, size = 0;
			(void)PE_parse_boot_argn("lv_cam_dial", &dial, sizeof(dial));
			if (dial != 0 && lavender_fw("liblv-camui.dylib", &size) != NULL) {
				strlcat(exec_inject_conf, "; /usr/lib/liblv-camui.dylib Camera", sizeof(exec_inject_conf));
			}
		}
		exec_inject_loaded = 1;
''')])
print('ok')
