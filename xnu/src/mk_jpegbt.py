"""lavender DIAG: who asks the JPEG service to encode (patch 1460, to be removed).

In Photo mode the kernel's JPEG service gets ~18 encodes a second of the preview frames while the viewfinder is
open. lv_jpeg_bt=N (default 0): the first N encode requests print the caller's user backtrace (frame pointers, 12
frames) with the task's dyld shared cache slide, every lv_jpeg_bt_every-th request (default 1):

  LV UBT tag tid T slide 0x... | pc .. lr .. | bt ...

usage: python mk_jpegbt.py XNU_TREE   (after mk_lvwait.py)
"""
import sys

tree = sys.argv[1]
K = f'{tree}/osfmk/kern/kern_stackshot.c'
s = open(K, newline='').read()
s += '''
/* lavender DIAG (mk_jpegbt.py): the current thread's user backtrace with the shared cache slide */
void lv_user_bt(const char *tag);

void
lv_user_bt(const char *tag)
{
	thread_t th = current_thread();
	task_t task = current_task();
	uint64_t pc = 0, lr = 0, fp = 0, bt[12] = {};
	unsigned nb = 0;
	uint32_t slide = 0;
	vm_shared_region_t sr = vm_shared_region_get(task);

	if (sr != NULL) {
		slide = sr->sr_slide;
		vm_shared_region_deallocate(sr);
	}
	if (th->machine.upcb != NULL) {
		pc = get_saved_state_pc(th->machine.upcb);
		lr = get_saved_state_lr(th->machine.upcb);
		fp = get_saved_state_fp(th->machine.upcb);
	}
	while (nb < 12 && fp != 0 && (fp & 7) == 0) {
		uint64_t fr[2];
		if (vm_map_read_user(task->map, fp, fr, sizeof(fr)) != KERN_SUCCESS) {
			break;
		}
		bt[nb++] = fr[1] & 0x0000007fffffffffULL;
		if (fr[0] <= fp) {
			break;
		}
		fp = fr[0];
	}
	printf("LV UBT %s tid %llu slide %#x | pc %#llx lr %#llx | bt %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx "
	    "%#llx %#llx %#llx\\n", tag, thread_tid(th), slide, pc & 0x0000007fffffffffULL, lr & 0x0000007fffffffffULL,
	    bt[0], bt[1], bt[2], bt[3], bt[4], bt[5], bt[6], bt[7], bt[8], bt[9], bt[10], bt[11]);
}
'''
open(K, 'w', newline='\n').write(s)

J = f'{tree}/iokit/Kernel/arm/LavenderJpeg.cpp'
s = open(J, newline='').read()
old = '''	uint32_t n = (uint32_t)OSIncrementAtomic(&s_jpeg_n);
	if (selector == 4) {'''
assert s.count(old) == 1
s = s.replace(old, '''	uint32_t n = (uint32_t)OSIncrementAtomic(&s_jpeg_n);
	if (selector == 4) {                    /* lavender DIAG (mk_jpegbt.py): who asks */
		static uint32_t bt_max = 0xffffffffu, bt_every = 1, bt_n;
		if (bt_max == 0xffffffffu) {
			bt_max = 0;
			PE_parse_boot_argn("lv_jpeg_bt", &bt_max, sizeof(bt_max));
			PE_parse_boot_argn("lv_jpeg_bt_every", &bt_every, sizeof(bt_every));
			bt_every = bt_every ? bt_every : 1;
		}
		if (bt_n < bt_max * bt_every && bt_n++ % bt_every == 0) {
			lv_user_bt(fWho);
		}
	}
	if (selector == 4) {''')
old = '''IOReturn
AppleJPEGDriverUserClient::externalMethod('''
assert s.count(old) == 1
s = s.replace(old, '''extern "C" void lv_user_bt(const char *tag);     /* lavender DIAG (mk_jpegbt.py) */

IOReturn
AppleJPEGDriverUserClient::externalMethod(''')
open(J, 'w', newline='\n').write(s)
print('mk_jpegbt: ok')
