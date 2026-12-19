"""DIAG: the photo's pixel path: what the interrupts say, four ways to start it in turns"""
import sys
p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
def r(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)
r('''static uint32_t sh_n;
static volatile uint64_t sh_chroma;''', '''static uint32_t sh_n, sv_k, sv_way;
static volatile uint64_t sh_chroma;''')
r('''			skip = 0;
			vf_shot = true;
			vf_start();
			vf_first = 0;
''', '''			skip = 0;
			sv_way = 4;
			(void)PE_parse_boot_argn("lv_sv", &sv_way, sizeof(sv_way));
			sv_way = sv_way > 3 ? sv_k++ % 4 : sv_way;
			vf_shot = true;
			if (sv_way == 1) {
				wr(cr_ispif, 0x248, 0xfffffffeu);
				IOSleep(2);
			}
			if (sv_way != 2) {
				vf_start();
				vf_first = 0;
			}
			if (sv_way == 3) {
				wr(cr_vfe, 0x0c4 + 0x2c * 2, 0);
				wr(cr_vfe, 0x0c4 + 0x2c * 3, 0);
				vf_first = 1;
			}
''')
r('''idle = 0, planes = 0;
''', '''idle = 0, planes = 0;
		uint32_t dn = 0, ds[14][4], dc[4] = { 0, 0, 0, 0 }, da0 = 0, da1 = 0, dis = 0, dr = 0;
		const uint64_t dt = mach_absolute_time();
''')
r('''			planes |= (s0 >> 10) & 3;               /* (mk_shotvfe.py) Y, CbCr written */
''', '''			planes |= (s0 >> 10) & 3;               /* (mk_shotvfe.py) Y, CbCr written */
			{
				const uint32_t is = rd(cr_ispif, 0x21c);
				wr(cr_ispif, 0x230, is);
				wr(cr_ispif, 0x01c, 1);
				da0 |= s0;
				da1 |= s1;
				dis |= is;
				dc[0] += s0 & 1;
				dc[1] += (s0 >> 4) & 1;
				dc[2] += (s0 >> 10) & 1;
				dc[3] += (s0 >> 11) & 1;
				dr += (s1 >> 29) & 1;
				if ((s0 | s1) != 0 && dn < 14) {
					uint64_t ns;
					absolutetime_to_nanoseconds(mach_absolute_time() - dt, &ns);
					ds[dn][0] = (uint32_t)(ns / 1000000);
					ds[dn][1] = s0;
					ds[dn][2] = s1;
					ds[dn++][3] = phase;
				}
				if (yuv && sv_way == 2 && dr == 2 && !vf_on) {
					vf_start();
					vf_first = 1;
				}
				if (vf_first && vf_on && (s0 & (1u << 4))) {
					wr(cr_vfe, 0x0c4 + 0x2c * 2, 1);
					wr(cr_vfe, 0x0c4 + 0x2c * 3, 1);
					wr(cr_vfe, 0x4ac, 1);
					vf_first = 0;
					phase = 1;
					planes = 0;
					continue;
				}
				if (vf_first) {
					IOSleep(1);
					idle++;
					continue;
				}
			}
''')
r('''	t2 = mach_absolute_time();
	if (got < n) {''', '''	t2 = mach_absolute_time();
	printf("LV SV: way %u end\\n", sv_way);
	if (got < n) {''')
r('''		bad += cam_write_table(&cam_stop, "stop");
		cam_quiet(60);
	}
	cr_w = keep_w; ''', '''		printf("LV SV: way %u got %u: sof %u upd %u Y %u C %u rdi sof %u, or %08x %08x ispif %08x, violation %x\\n", sv_way, got, dc[0], dc[1], dc[2],
		    dc[3], dr, da0, da1, dis, rd(cr_vfe, 0x07c));
		for (uint32_t i = 0; i < dn; i++) {
			printf("LV SV:   %u ms: %08x %08x phase %u\\n", ds[i][0], ds[i][1], ds[i][2], ds[i][3]);
		}
		bad += cam_write_table(&cam_stop, "stop");
		cam_quiet(60);
	}
	cr_w = keep_w; ''')
open(p, 'w', newline='\n').write(s)
print('diag ok')
