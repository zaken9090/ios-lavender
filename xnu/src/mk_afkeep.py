"""lavender: the lens does not move for a focus request that finds the picture as sharp as it was (patch 1599).

iOS asks for focus at every camera start, so at every change of mode. The contrast AF answered with a climb from
the locked code: the lens a step up, two down, back - three or four jumps of 32 codes that the user hears, and in
15 minutes of a manual session 90 such climbs ended a median of 27 codes from where they began (the noise of the
measurement). An iPhone's focus pixels tell it that nothing has to move; here the sharpness can: the request's
first measurement is taken at the locked code without moving the lens anyway.

New: a request in the first lv_af_keep_fr frames (60) after a camera start, with the lens on the locked code, the
sharpness within lv_af_keep per cent (15; twice that upwards) of the sharpness at the lock and the brightness
within 25 of it, is answered at once: "AF kept at code N". Everything else climbs as before, and so does a later
request (a tap on the picture) and the watch for a changed scene. lv_af_keep=0: always climb.

Also a try, off by default: lv_af_glide=N moves the AF's lens in steps of at most N codes (and at least an eighth
of the way), each written when the actuator stands (mk_actwait.py) - to be judged by the microphone's level.

usage: python mk_afkeep.py XNU_TREE   (after mk_cmdquiet.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new, n in pairs:
        assert s.count(old) == n, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch(tree + '/iokit/Kernel/arm/LavenderIsp.cpp', [(
    '''static uint32_t s_af_local = 1;
''',
    '''static uint32_t s_af_local = 1;
/* (mk_afkeep.py) lv_af_keep: per cent the sharpness may be under the lock's for a request after a start to be
 * answered without a move (0: always climb); lv_af_keep_fr: for so many frames after the start */
static uint32_t s_af_keep = 15, s_af_keep_fr = 60;
static volatile uint32_t s_af_keep_left;
''', 1), (
    '''	if (s_afs.phase == 0 && s_afs.oneshot) {
		isp_af_rescan("asked by iOS", mean);    /* (mk_afios.py; mk_aflocal.py: a climb once locked) */
		return;
	}
''',
    '''	if (s_afs.phase == 0 && s_afs.oneshot) {
		const int km = (int)mean - (int)s_afs.lockmean;
		if (s_af_keep != 0 && s_af_keep_left != 0 && s_afs.lockv != 0 && code != s_afs.best) {
			return;                         /* (mk_afkeep.py) the start's glide is on its way to the locked code */
		}
		if (s_af_keep != 0 && s_af_keep_left != 0 && s_afs.lockv != 0 && code == s_afs.best && km >= -25 && km <= 25 &&
		    (uint64_t)v * 100 >= (uint64_t)s_afs.lockv * (100 - (s_af_keep > 90 ? 90 : s_af_keep)) &&
		    (uint64_t)v * 100 <= (uint64_t)s_afs.lockv * (100 + 2 * s_af_keep)) {
			/* (mk_afkeep.py) as sharp as at the lock: the request is answered, the lens stays */
			s_afs.oneshot = 0;
			s_afs.drift = 0;
			s_afs.lastpos = isp_af_pos(s_afs.best);
			s_afs.lastscore = v;
			LOG("AF kept at code %u (asked by iOS %u frames after the start: sharpness %u, at the lock %u)", s_afs.best,
			    s_af_keep_fr - s_af_keep_left, v, s_afs.lockv);
			return;
		}
		isp_af_rescan("asked by iOS", mean);    /* (mk_afios.py; mk_aflocal.py: a climb once locked) */
		return;
	}
''', 1), (
    '''	uint32_t v = s_af_sharp;
	/* scans start only on a settled exposure: the mean within 4 of the last frame's for 6 frames */
''',
    '''	uint32_t v = s_af_sharp;
	if (s_af_keep_left != 0) {              /* (mk_afkeep.py) frames since the camera's start */
		s_af_keep_left--;
	}
	/* scans start only on a settled exposure: the mean within 4 of the last frame's for 6 frames */
''', 1), (
    '''		LOG("t=%u camera started (channel %llu): %s frames at %u fps", isp_ms(),
''',
    '''		s_af_keep_left = s_af_keep_fr;          /* (mk_afkeep.py) */
		LOG("t=%u camera started (channel %llu): %s frames at %u fps", isp_ms(),
''', 1), (
    '''	PE_parse_boot_argn("lv_af_local", &s_af_local, sizeof(s_af_local));     /* (mk_aflocal.py) */
''',
    '''	PE_parse_boot_argn("lv_af_local", &s_af_local, sizeof(s_af_local));     /* (mk_aflocal.py) */
	PE_parse_boot_argn("lv_af_keep", &s_af_keep, sizeof(s_af_keep));        /* (mk_afkeep.py) */
	PE_parse_boot_argn("lv_af_keep_fr", &s_af_keep_fr, sizeof(s_af_keep_fr));
''', 1),
])

patch(tree + '/bsd/dev/sweet_cam.c', [(
    '''		} else if (cam_act.ok && !cam_front && af != 0xffffffffu && af != cam_live_af && !cam_act_busy()) {   /* (mk_actwait.py) */
			werr |= cam_act_move(af) << 8;
		}
''',
    '''		} else if (cam_act.ok && !cam_front && af != 0xffffffffu && af != cam_live_af && !cam_act_busy()) {   /* (mk_actwait.py) */
			/* lavender (mk_afkeep.py) lv_af_glide=N: steps of N codes at most, an eighth of the way at least */
			static uint32_t glide = ~0u;
			const uint32_t at = cam_live_af;
			if (glide == ~0u) {
				glide = 0;
				(void)PE_parse_boot_argn("lv_af_glide", &glide, sizeof(glide));
			}
			if (glide != 0 && at != 0xffffffffu) {
				const uint32_t d = at > af ? at - af : af - at;
				uint32_t st = (d + 7) / 8 > glide ? (d + 7) / 8 : glide;
				st = st > d ? d : st;
				werr |= cam_act_move(at > af ? at - st : at + st) << 8;
			} else {
				werr |= cam_act_move(af) << 8;
			}
		}
''', 1),
])
print('mk_afkeep: ok')
