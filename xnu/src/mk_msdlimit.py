"""lavender: mediaserverd's memory limit has room for the GPU driver that lives in it (patch 1551).

iOS gives mediaserverd 75 MB. On an iPhone most of the GPU driver's memory is elsewhere (the kernel's AGX driver, the compiler
service); here Mesa, its shaders and LVMetal are in the process: ~40 MB of the 54 it holds after its preparation. With the
telephoto channel (patch 1550) iOS also prepares Portrait's real effects: 86-104 MB, killed at every start. The limit stays, with
lv_msd_extra (60) MB more. (backboardd, which has Mesa as well, has had no limit since the base.)

usage: python mk_msdlimit.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/bsd/kern/kern_memorystatus.c'
s = open(p, newline='').read()
a = '''		memlimit_active_is_fatal = memlimit_inactive_is_fatal = FALSE;
	}
#endif
'''
assert s.count(a) == 1
s = s.replace(a, '''		memlimit_active_is_fatal = memlimit_inactive_is_fatal = FALSE;
	}
	/* lavender (mk_msdlimit.py): the GPU driver's memory is in the process here */
	if (update_memlimit && strcmp(p->p_name, "mediaserverd") == 0) {
		uint32_t extra = 60;
		(void)PE_parse_boot_argn("lv_msd_extra", &extra, sizeof(extra));
		memlimit_active += memlimit_active > 0 ? (int32_t)extra : 0;
		memlimit_inactive += memlimit_inactive > 0 ? (int32_t)extra : 0;
		printf("LV: mediaserverd's memory limit: %d MB active, %d inactive\\n", memlimit_active, memlimit_inactive);
	}
#endif
''')
open(p, 'w', newline='\n').write(s)
print('mk_msdlimit: ok')
