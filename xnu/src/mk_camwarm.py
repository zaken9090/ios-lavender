r"""lavender: the camera's RDI path stays set between live sessions (patch 1425).

Every live session after the first of a boot (photo -> video, the camera reopened) got start-of-frame interrupts
but the write master only overflowed: nothing reached memory, so iOS showed a black preview and restarted the
stream every ~2.5 s. The SMMU bank and stream entries, the VBIF and the VFE registers we set read back the same as
in the first session; leaving the VFE powered and clocked, skipping the bus halt or writing the stream entries
again did not help: the path does not survive our stop + set-up sequence a second time.

Now the path (CSIPHY, CSID, ISPIF, VFE write master, their clocks and power domain) is set up once and stays set
when a session stops; only the sensor (its stop table, rails, clock) and the lens actuator go off. The next
session of the same camera only gives the write master its buffer again and clears the VFE's status. Another
camera (front <-> back), or lv:camraw, takes the path down and sets it up afresh. lv_cam_warm=0: the old way.

usage: python mk_camwarm.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, pairs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (rel, s.count(old), old[:70])
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch('bsd/dev/sweet_cam.c', [
('''static unsigned cr_nb = 1;
''', '''static unsigned cr_nb = 1;
/* lavender (mk_camwarm.py): the path is still set from an earlier live session (of camera cr_path_front) */
static unsigned cr_path_up, cr_path_front;
static bool cam_rdi_off(void);
'''),
('''	memset((void *)cr_buf, 0xa5, RDI_BUF);
''', '''	memset((void *)cr_buf, 0xa5, RDI_BUF);
	/* lavender (mk_camwarm.py): the same camera again: the write master's buffer and a clean status only */
	if (cr_path_up && cr_path_front != cam_front) {
		(void)cam_rdi_off();
	}
	if (cr_path_up) {
		wr(cr_vfe, 0x064, 0xffffffffu);
		wr(cr_vfe, 0x068, 0xffffffffu);
		wr(cr_vfe, 0x058, 1);
		wr(cr_vfe, 0x0a4, (uint32_t)cr_buf_pa);
		wr(cr_vfe, 0x0ac, (uint32_t)cr_buf_pa);
		wr(cr_vfe, 0x4ac, 2);
		printf("LV CAM: rdi: the path is still set from the last session\\n");
		return true;
	}
'''),
('''	/* CSIPHY lanes off, ISPIF frame boundary off, VFE bus halt and reset, CSID reset */''',
 '''	/* CSIPHY lanes off, ISPIF frame boundary off, VFE bus halt and reset, CSID reset */
	cr_path_up = 0;                         /* (mk_camwarm.py) */'''),
('''	cam_live_up = 0;
	cam_act_off();                          /* lavender (mk_af.py) */
	(void)cam_write_table(&cam_stop, "stop");
	IOSleep(50);
	(void)cam_rdi_off();''', '''	cam_live_up = 0;
	cam_act_off();                          /* lavender (mk_af.py) */
	(void)cam_write_table(&cam_stop, "stop");
	IOSleep(50);
	uint32_t warm = 1;                      /* (mk_camwarm.py) the path stays set for the next session */
	(void)PE_parse_boot_argn("lv_cam_warm", &warm, sizeof(warm));
	if (warm) {
		cr_path_up = 1;
		cr_path_front = cam_front;
	} else {
		(void)cam_rdi_off();
	}'''),
])
print('ok')
