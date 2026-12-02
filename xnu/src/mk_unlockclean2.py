"""lavender: the write-unlock clean for every surface the GPU may read (patch 1228; lv_surf_wclean=2 default,
1 = only surfaces the GPU never drew into, as xnu 1225; 0 = none).

After 1224/1225 a dark navy box still flashed behind the lock screen's network indicator for a moment after the
screen came on (run nb4: in the GL frame, so in what the GPU read): the status bar's surface is drawn by the GPU
and by a CPU, and 1225 left surfaces the GPU had drawn into out - the GPU sampled what memory held from before
(the indicator over the blue home screen). With 1224 a new surface's zeroes no longer sit dirty in a cache, so a
clean at a write unlock writes only what that CPU drew since: now for those surfaces too, and for surfaces around a
task's memory (wrapped) when the kernel has them mapped.

usage: python mk_unlockclean2.py XNU_TREE   (after mk_metalinstall.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/SweetSurface.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	if (lv_wclean_on == 99) {
		lv_wclean_on = 1;''', '''	if (lv_wclean_on == 99) {
		lv_wclean_on = 2;               /* lavender (mk_unlockclean2.py): GPU-drawn and wrapped surfaces too */''')
sub('''	if (!lv_wclean_on || s->gpuPool || s->wrapped || s->gpuWriter != 0) {
		return;
	}''', '''	if (!lv_wclean_on || s->gpuPool || (lv_wclean_on == 1 && (s->wrapped || s->gpuWriter != 0))) {
		return;
	}''')
open(p, 'w', newline='\n').write(s)
print('ok')
