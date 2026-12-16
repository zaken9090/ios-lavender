"""DIAG only (never in the repo's final set): per-band start delay, wall and cpu time of the scaled M2S rows; the
1477 path toggled every 60 jobs."""
import sys
p = sys.argv[1]
s = open(p, newline='').read()
def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:70])
    s = s.replace(a, b)
sub('''static void
m2s_sband_worker(void *arg, wait_result_t)
{''', '''extern "C" uint64_t thread_get_runtime_self(void);
static uint64_t lvd_t0, lvd_dly[8], lvd_wall[8], lvd_cpu[8], lvd_total;
static uint32_t lvd_n;
static void
m2s_sband_worker(void *arg, wait_result_t)
{''')
call = '''		m2s_scale420(s_sj.s, s_sj.d, s_sj.rot, s_sj.tf, s_sj.x0, s_sj.y0, s_sj.stepx, s_sj.stepy, s_sj.dx, s_sj.dy, s_sj.dw, s_sj.dh,
		    s_sj.nearest, s_sj.j[k + 1], s_sj.j[k + 2]);
'''
sub(call, '''		uint64_t lt = mach_absolute_time(), lc = thread_get_runtime_self();
		lvd_dly[k + 1] += lt - lvd_t0;
''' + call + '''		lvd_cpu[k + 1] += thread_get_runtime_self() - lc;
		lvd_wall[k + 1] += mach_absolute_time() - lt;
''')
sub('''	OSMemoryBarrier();
	IOLockLock(s_m2s_slock);
	s_m2s_sdone = 0;''', '''	lvd_t0 = mach_absolute_time();
	OSMemoryBarrier();
	IOLockLock(s_m2s_slock);
	s_m2s_sdone = 0;''')
sub('''	m2s_scale420(s, d, rot, tf, x0, y0, stepx, stepy, dx, dy, dw, dh, nearest, 0, s_sj.j[1]);
''', '''	uint64_t lt = mach_absolute_time(), lc = thread_get_runtime_self();
	m2s_scale420(s, d, rot, tf, x0, y0, stepx, stepy, dx, dy, dw, dh, nearest, 0, s_sj.j[1]);
	lvd_cpu[0] += thread_get_runtime_self() - lc;
	lvd_wall[0] += mach_absolute_time() - lt;
''')
sub('''	bool ok = s_m2s_sdone >= n;
''', '''	bool ok = s_m2s_sdone >= n;
	lvd_total += mach_absolute_time() - lvd_t0;
	if (++lvd_n == 60) {
		uint64_t v[25];
		for (int k = 0; k < 8; k++) {
			v[k] = lvd_dly[k]; v[8 + k] = lvd_wall[k]; v[16 + k] = lvd_cpu[k];
		}
		v[24] = lvd_total;
		for (int k = 0; k < 25; k++) {
			uint64_t ns;
			absolutetime_to_nanoseconds(v[k], &ns);
			v[k] = ns / 60000;
		}
		LOG("DIAGB col %u total %llu us | delay/wall/cpu caller 0/%llu/%llu s1 %llu/%llu/%llu s2 %llu/%llu/%llu s3 %llu/%llu/%llu s4 %llu/%llu/%llu | rows %u %u %u %u %u",
		    s_m2s_col, v[24], v[8], v[16], v[1], v[9], v[17], v[2], v[10], v[18], v[3], v[11], v[19], v[4], v[12], v[20],
		    s_sj.j[1], s_sj.j[2], s_sj.j[3], s_sj.j[4], s_sj.j[5]);
		bzero(lvd_dly, sizeof(lvd_dly)); bzero(lvd_wall, sizeof(lvd_wall)); bzero(lvd_cpu, sizeof(lvd_cpu));
		lvd_total = 0; lvd_n = 0;
		s_m2s_col = !s_m2s_col;
	}
''')
open(p, 'w', newline='\n').write(s)
print('diag ok')
