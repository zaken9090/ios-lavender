"""lavender: mediaserverd's memory limit has room for the GPU driver that lives in it (patch 1551).

iOS gives mediaserverd 75 MB. On an iPhone most of the GPU driver's memory is elsewhere (the kernel's AGX driver, the compiler
service); here Mesa, its shaders and LVMetal are in the process: ~40 MB of the 54 it holds after its preparation. With the
telephoto channel (patch 1550) iOS also prepares Portrait's real effects: 86-104 MB, killed at every start. The limit stays, but
never under 75 + lv_msd_extra (60) MB, on both ways it is set (launchd's spawn, RunningBoard's properties). (backboardd, which has Mesa as well, has had no limit since the base.)

usage: python mk_msdlimit.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/bsd/kern/kern_memorystatus.c'
s = open(p, newline='').read()
def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''int
memorystatus_update(proc_t p, int priority, uint64_t user_data,''', '''/* lavender (mk_msdlimit.py): the GPU driver's memory is in mediaserverd here: no limit under 75 + lv_msd_extra (60) MB */
static int32_t
lv_msd_limit(int32_t mb)
{
	uint32_t extra = 60;
	(void)PE_parse_boot_argn("lv_msd_extra", &extra, sizeof(extra));
	return mb > 0 && mb < 75 + (int32_t)extra ? 75 + (int32_t)extra : mb;
}

int
memorystatus_update(proc_t p, int priority, uint64_t user_data,''')
sub('''		memlimit_active_is_fatal = memlimit_inactive_is_fatal = FALSE;
	}
#endif
''', '''		memlimit_active_is_fatal = memlimit_inactive_is_fatal = FALSE;
	}
	if (update_memlimit && strcmp(p->p_name, "mediaserverd") == 0) {
		memlimit_active = lv_msd_limit(memlimit_active);
		memlimit_inactive = lv_msd_limit(memlimit_inactive);
	}
#endif
''')
sub('''		p_entry->memlimit_active_attr = p_entry->memlimit_inactive_attr = 0;
	}
#endif
''', '''		p_entry->memlimit_active_attr = p_entry->memlimit_inactive_attr = 0;
	}
	if (strcmp(p->p_name, "mediaserverd") == 0) {
		p_entry->memlimit_active = lv_msd_limit(p_entry->memlimit_active);
		p_entry->memlimit_inactive = lv_msd_limit(p_entry->memlimit_inactive);
	}
#endif
''')
open(p, 'w', newline='\n').write(s)
print('mk_msdlimit: ok')
