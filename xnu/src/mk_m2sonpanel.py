"""lavender DIAG: does M2S write a surface the framebuffer holds on the panel? (patch 1474, DIAG, to be removed)

usage: python mk_m2sonpanel.py XNU_TREE
"""
import sys

tree = sys.argv[1]
fb = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
m2 = f'{tree}/iokit/Kernel/arm/LavenderM2Scaler.cpp'
s = open(fb, newline='').read()
old = '''static AppleCLCD *sweet_cons_fb;'''
assert s.count(old) == 1
s = s.replace(old, old + '''
extern "C" int lv_fb_holds(SweetSurface *s);    /* DIAG mk_m2sonpanel.py */''')
# the function after the class (at file end)
s += '''
/* DIAG (mk_m2sonpanel.py): 1 pending, 2 shown, 4 retiring */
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
old = '''extern "C" void *topaz_gpu_pool_cached(uint64_t pa);      /* TopazAdreno.cpp (mk_fbyuv.py) */'''
assert s.count(old) == 1
s = s.replace(old, old + '''
extern "C" int lv_fb_holds(SweetSurface *s);    /* DIAG mk_m2sonpanel.py */
static uint32_t lv_onp_n, lv_onp_hit[8];''')
old = '''		uint64_t t1 = mach_absolute_time();'''
assert s.count(old) == 1
s = s.replace(old, '''		{       /* DIAG mk_m2sonpanel.py */
			int h = lv_fb_holds(d.s);
			lv_onp_n++;
			lv_onp_hit[h & 7]++;
			if (h != 0 && lv_onp_hit[h & 7] <= 5) {
				LOG("DIAG on panel: %s writes surface %u held %#x", who, did, h);
			}
			if ((lv_onp_n % 300) == 0) {
				LOG("DIAG on panel: %u writes: free %u pending %u shown %u retiring %u", lv_onp_n, lv_onp_hit[0], lv_onp_hit[1],
				    lv_onp_hit[2], lv_onp_hit[4]);
			}
		}
''' + old)
open(m2, 'w', newline='\n').write(s)

s = open(fb, newline='').read()
old = '''	OSAddAtomic64(on ? 1 : -1, (volatile SInt64 *)((uint8_t *)s->state->getBytesNoCopy() + 0x18));'''
assert s.count(old) == 1
s = s.replace(old, '''	static int cat = -1;            /* DIAG lv_fb_holdcat: 1 category 0 (as before), 2 category 1, 3 both */
	if (cat < 0) {
		cat = 1;
		PE_parse_boot_argn("lv_fb_holdcat", &cat, sizeof(cat));
	}
	SInt64 one = (cat & 1 ? 1 : 0) + (cat & 2 ? (SInt64)1 << 32 : 0);
	OSAddAtomic64(on ? one : -one, (volatile SInt64 *)((uint8_t *)s->state->getBytesNoCopy() + 0x18));''')
open(fb, 'w', newline='\n').write(s)
print('mk_m2sonpanel: ok')
