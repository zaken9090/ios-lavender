"""lavender: how long a camera's start takes, step by step (patch 1567).

A switch between the back and the front camera took 0.7-1 s to the first frame. One line at "streaming" now says where:
  LV CAM: start: lib N, power N, sensor tables N, module data N, path N ms
(lib: the maker's library from the vendor partition; power: rails, clocks, reset; sensor tables: init + mode over CCI;
module data: the module's OTP and lens shading; path: actuator, RDI path, start table).

usage: python mk_camtime.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''cam_thread(void *arg __unused, wait_result_t w __unused)
{''', '''cam_thread(void *arg __unused, wait_result_t w __unused)
{
	cam_tm[0] = mach_absolute_time();      /* lavender (mk_camtime.py) */''')
sub('''	if (cam_mode && cam_lib == NULL && !cam_lib_load()) {
		cam_busy = 0;
		return;
	}
	if (cam_mmcc == 0) {''', '''	if (cam_mode && cam_lib == NULL && !cam_lib_load()) {
		cam_busy = 0;
		return;
	}
	cam_tm[1] = mach_absolute_time();      /* (mk_camtime.py) */
	if (cam_mmcc == 0) {''')
sub('''	if (ok && cci_reset()) {
		if (cam_mode == 2) {''', '''	cam_tm[2] = mach_absolute_time();      /* (mk_camtime.py) */
	if (ok && cci_reset()) {
		if (cam_mode == 2) {''')
sub('''	int bad = cam_write_table(&cam_init, "init") + cam_write_table(&cam_mode_tab, "mode");
	cam_maker();                            /* (mk_cammod.py) */
	cam_lsc_load();                         /* (mk_lsc.py) */
''', '''	int bad = cam_write_table(&cam_init, "init") + cam_write_table(&cam_mode_tab, "mode");
	cam_tm[3] = mach_absolute_time();      /* (mk_camtime.py) */
	cam_maker();                            /* (mk_cammod.py) */
	cam_lsc_load();                         /* (mk_lsc.py) */
	cam_tm[4] = mach_absolute_time();
''')
sub('''	printf("LV CAM: live: %s camera streaming %ux%u (%d table errors)\\n", cam_front ? "front" : "main", RDI_W, RDI_H, bad);
''', '''	printf("LV CAM: live: %s camera streaming %ux%u (%d table errors)\\n", cam_front ? "front" : "main", RDI_W, RDI_H, bad);
	if (cam_tm[4] != 0) {                   /* (mk_camtime.py) the first session only, not a resume */
		uint64_t ms[5];
		cam_tm[5] = mach_absolute_time();
		for (int i = 0; i < 5; i++) {
			absolutetime_to_nanoseconds(cam_tm[i + 1] - cam_tm[i], &ms[i]);
			ms[i] /= 1000000;
		}
		printf("LV CAM: start: lib %llu, power %llu, sensor tables %llu, module data %llu, path %llu ms\\n", ms[0], ms[1], ms[2],
		    ms[3], ms[4]);
		cam_tm[4] = 0;
	}
''')
sub('''static uint32_t cr_ispif_cmd = 0xffffffffu;
''', '''static uint32_t cr_ispif_cmd = 0xffffffffu;
static uint64_t cam_tm[6];             /* lavender (mk_camtime.py) a camera start's steps */
''')
open(p, 'w', newline='\n').write(s)
print('mk_camtime: ok')
