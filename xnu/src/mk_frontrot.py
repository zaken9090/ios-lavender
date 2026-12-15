"""lavender: the front camera's picture turned by 180 degrees in the ISP (patch 1463).

The user saw the front camera upside down (2026-12-15). The phone's front sensor (OV13855) is mounted at 270
degrees, the rear one at 90; iOS (D22) turns both cameras' frames the same way, so the front picture came out turned
by half a turn. The ISP's conversion now writes each front row to the opposite row, right to left (luma bytes and
the chroma pairs), which is the half turn at no extra pass: preview, video and stills alike.

Boot-arg lv_cam_front_rot=0: as before.

usage: python mk_frontrot.py XNU_TREE   (after mk_isp709.py)
"""
import sys

p = f'{sys.argv[1]}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:80], s.count(old))
    s = s.replace(old, new)


sub('''static void
isp_band(unsigned k)
{''', '''/* lavender (mk_frontrot.py): the front camera's rows written turned by 180 degrees (lv_cam_front_rot) */
static uint32_t s_front_rot = 1;

static void
isp_row_out(uint8_t *va, const struct sweet_surface_plane *yp, const struct sweet_surface_plane *cp, uint32_t y,
    uint32_t W, uint32_t H, const uint8_t *yo, const uint8_t *co, bool rot)
{
	if (!rot) {
		memcpy(va + yp->offset + (uint64_t)y * yp->bytesPerRow, yo, W);
		if ((y & 1) == 0) {
			memcpy(va + cp->offset + (uint64_t)(y / 2) * cp->bytesPerRow, co, W);
		}
		return;
	}
	uint8_t *yd = va + yp->offset + (uint64_t)(H - 1 - y) * yp->bytesPerRow;
	for (uint32_t x = 0; x < W; x++) {
		yd[x] = yo[W - 1 - x];
	}
	if ((y & 1) == 0) {                     /* rows y, y + 1 -> H - 2 - y, H - 1 - y: chroma row (H - 1 - y) / 2 */
		uint8_t *cd = va + cp->offset + (uint64_t)((H - 1 - y) / 2) * cp->bytesPerRow;
		for (uint32_t x = 0; x + 1 < W; x += 2) {
			cd[W - 2 - x] = co[x];
			cd[W - 1 - x] = co[x + 1];
		}
	}
}

static void
isp_band(unsigned k)
{''')

sub('''		memcpy(yout, yo, W);
		if (cout != NULL) {
			memcpy(cout, co, W);
		}
		if (s_job.va2 != NULL) {                /* (mk_ispdual.py) the same rows into the second image */
			memcpy(s_job.va2 + s_job.yp2->offset + (uint64_t)y * s_job.yp2->bytesPerRow, yo, W);
			if (cout != NULL) {
				memcpy(s_job.va2 + s_job.cp2->offset + (uint64_t)(y / 2) * s_job.cp2->bytesPerRow, co, W);
			}
		}''', '''		/* (mk_frontrot.py) the rows out, the front camera's turned by 180 degrees */
		(void)yout;
		(void)cout;
		isp_row_out(s_job.va, s_job.yp, s_job.cp, y, W, H, yo, co, front && s_front_rot != 0);
		if (s_job.va2 != NULL) {                /* (mk_ispdual.py) the same rows into the second image */
			isp_row_out(s_job.va2, s_job.yp2, s_job.cp2, y, W, H, yo, co, front && s_front_rot != 0);
		}''')

sub('''	PE_parse_boot_argn("lv_af_log", &s_af_log, sizeof(s_af_log));''',
    '''	PE_parse_boot_argn("lv_af_log", &s_af_log, sizeof(s_af_log));
	PE_parse_boot_argn("lv_cam_front_rot", &s_front_rot, sizeof(s_front_rot));      /* (mk_frontrot.py) */''')

open(p, 'w', newline='\n').write(s)
print('mk_frontrot: ok')
