"""lavender: M2S does not draw for 30 ms into a picture the panel is scanning (patch 1474).

The user saw tears in the Camera's Slo-mo preview. A DIAG (removed) showed ~20 % of the M2S preview rotations
writing a surface the framebuffer had on the panel (shown, scanned directly by the MDP): mediaserverd's preview pool
hands a buffer out again once CoreAnimation lets it go, whatever its use count (holding it in category 0, 1 or
both changed nothing; runs op1216a-c). M2S wrote such a surface in place for ~30 ms, so the panel showed the old
frame above and the new one below (run sm1216c, the torch switched on during the preview). Now a destination the
framebuffer holds on the panel is drawn in M2S's own buffer and copied in at the end (~1-2 ms). Boot-arg
lv_m2s_shown=0: in place as before.

usage: python mk_m2sshown.py XNU_TREE
"""
import sys

tree = sys.argv[1]
fb = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
m2 = f'{tree}/iokit/Kernel/arm/LavenderM2Scaler.cpp'


def sub(s, old, new):
    assert s.count(old) == 1, (old[:70], s.count(old))
    return s.replace(old, new)


s = open(fb, newline='').read()
s = sub(s, '''static AppleCLCD *sweet_cons_fb;''', '''static AppleCLCD *sweet_cons_fb;
extern "C" int lv_fb_holds(SweetSurface *s);    /* lavender (mk_m2sshown.py) */''')
s += '''
/* lavender (mk_m2sshown.py): is the surface on the panel? 1 pending, 2 shown, 4 replaced at the last vsync */
extern "C" int
lv_fb_holds(SweetSurface *s)
{
	AppleCLCD *fb = sweet_cons_fb;
	int r = 0;
	if (fb == NULL || s == NULL || fb->fLock == NULL) {
		return 0;
	}
	IOLockLock(fb->fLock);
	for (int i = 0; i < 4; i++) {
		r |= (fb->fPendHold[i] == s ? 1 : 0) | (fb->fShowHold[i] == s ? 2 : 0) | (fb->fRetireHold[i] == s ? 4 : 0);
	}
	IOLockUnlock(fb->fLock);
	return r;
}
'''
open(fb, 'w', newline='\n').write(s)

s = open(m2, newline='').read()
s = sub(s, '''extern "C" void *topaz_gpu_pool_cached(uint64_t pa);      /* TopazAdreno.cpp (mk_fbyuv.py) */''',
        '''extern "C" void *topaz_gpu_pool_cached(uint64_t pa);      /* TopazAdreno.cpp (mk_fbyuv.py) */
extern "C" int lv_fb_holds(SweetSurface *s);    /* SweetFramebuffer.cpp (mk_m2sshown.py) */
static uint32_t s_m2s_shown = 1, s_m2s_shown_n;''')
s = sub(s, '''				sweet_dcache_flush((vm_offset_t)tv, d.s->allocSize);    /* no stale lines over what is kept */
				dva = tv;
				db = tv;
				din = true;''', '''				sweet_dcache_flush((vm_offset_t)tv, d.s->allocSize);    /* no stale lines over what is kept */
				dva = tv;
				/* (mk_m2sshown.py) on the panel: drawn in M2S's buffer, copied in at the end */
				if (!(s_m2s_shown && (lv_fb_holds(d.s) & 7) != 0 && ++s_m2s_shown_n != 0)) {
					db = tv;
					din = true;
				}''')
s = sub(s, '''	PE_parse_boot_argn("lv_m2s_log", &s_m2s_log, sizeof(s_m2s_log));''', '''	PE_parse_boot_argn("lv_m2s_log", &s_m2s_log, sizeof(s_m2s_log));
	PE_parse_boot_argn("lv_m2s_shown", &s_m2s_shown, sizeof(s_m2s_shown));     /* (mk_m2sshown.py) */''')
open(m2, 'w', newline='\n').write(s)
print('mk_m2sshown: ok')
