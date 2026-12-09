"""lavender: two once-a-second diagnostics are not on by default any more, and the metrics thread times itself (patch 1343).

With the screen off the kernel's own threads used 2.8 % of a core (run kt1): lv_metrics_thread 0.7 and
lv_mix 0.5 of them.
  - lv_mix: the mirror's verifier (LVMIX verify / at / user lines, with a call onto every 4 KiB core) ran
    every 10 s; it has said "bad 0" since phase D. Default now 60 s (lv_mix_verify).
  - LVT line (TLB misses per core, mk_tlbstat.py): a call onto every core each second for a study that is
    over. Default off (lv_tlbstat=1 turns it on).
  - DIAG: lv_metrics_self=1 adds an "LVX" line every 60 lines: the metrics thread's own CPU time per line,
    split into the LVM line, the LVP line (the walk over the processes) and the rest.

usage: python mk_idledef.py XNU_TREE   (after mk_lpassclk.py)
"""
import sys

tree = sys.argv[1]


def patch(path, subs):
    s = open(path, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/osfmk/arm/pmap/pmap_shadow.c', [('''static uint32_t lvm_verify_s = 10;
''', '''static uint32_t lvm_verify_s = 60;              /* (mk_idledef.py: was 10) */
''')])

patch(f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp', [('''		absolutetime_to_nanoseconds(now - before, &ns);
		if (before == 0) {
			ns = 0;
		}
		before = now;
		core_load(pct);
''', '''		/* lavender (mk_idledef.py): lv_metrics_self=1: what this thread itself costs, every 60 lines */
		static uint32_t self_on = 2;
		static uint64_t self_t[4];
		uint64_t r0 = thread_get_runtime_self(), r1, r2, r3;
		if (self_on == 2) {
			self_on = 0;
			(void)PE_parse_boot_argn("lv_metrics_self", &self_on, sizeof(self_on));
		}

		absolutetime_to_nanoseconds(now - before, &ns);
		if (before == 0) {
			ns = 0;
		}
		before = now;
		core_load(pct);
'''), ('''		if (top_n != 0 && !quiet) {
			proc_line(ns);
		}
''', '''		r1 = thread_get_runtime_self();
		if (top_n != 0 && !quiet) {
			proc_line(ns);
		}
		r2 = thread_get_runtime_self();
'''), ('''			static uint32_t tlbstat = 2;
			if (tlbstat == 2) {
				tlbstat = 1;
''', '''			static uint32_t tlbstat = 2;
			if (tlbstat == 2) {
				tlbstat = 0;                    /* (mk_idledef.py: was on) */
'''), ('''			IOLog("LVK khz %u %u %u %u\\n", core[0].khz, core[1].khz, core[2].khz, core[3].khz);
		}
		lines++;
''', '''			IOLog("LVK khz %u %u %u %u\\n", core[0].khz, core[1].khz, core[2].khz, core[3].khz);
		}
		if (self_on != 0) {
			uint64_t us[4];
			r3 = thread_get_runtime_self();
			self_t[0] += r1 - r0;
			self_t[1] += r2 - r1;
			self_t[3] += r3 - r2;
			if (lines % 60 == 59) {
				for (int i = 0; i < 4; i++) {
					absolutetime_to_nanoseconds(self_t[i], &us[i]);
					us[i] /= 60000;
					self_t[i] = 0;
				}
				IOLog("LVX us a line: LVM %llu, LVP %llu, the rest %llu\\n", us[0], us[1], us[3]);
			}
		}
		lines++;
''')])
print('mk_idledef: ok')
