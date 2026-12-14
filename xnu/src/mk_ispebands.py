r"""lavender: conversion bands on the Silver cores too (patch 1453).

The raw-to-4:2:0 conversion ran in four bands on the Gold cores; at the sensor's 120 frames/s it took all four
of them (kernel_task ~290 %) while the four Silver cores stayed idle, and mediaserverd and the encoder starved
(run hf1214d). Now lv_cam_ebands (default 0, up to 4) more band threads are bound to the E (Silver) cluster and
the rows are split by weight: a Gold band 100, a Silver band lv_cam_ewt (default 40).

usage: python mk_ispebands.py XNU_TREE
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''#define ISP_NBAND 4
''', '''#define ISP_NBAND 8                     /* lavender (mk_ispebands.py): 4 Gold + up to 4 Silver */
#define ISP_NGOLD 4
extern "C" void thread_bind_cluster_type(thread_t, char, bool);
static uint32_t s_cam_ebands, s_cam_ewt = 40;
static uint32_t s_band_y[ISP_NBAND + 1];        /* (mk_ispebands.py) band k: rows s_band_y[k] .. s_band_y[k + 1] */
''')

sub('''static uint32_t s_cam_bands = ISP_NBAND, s_band_threads;''',
    '''static uint32_t s_cam_bands = ISP_NGOLD, s_band_threads;''')

sub('''	uint32_t y0 = (H * k / s_job.bands) & ~1u, y1 = k + 1 == s_job.bands ? H : (H * (k + 1) / s_job.bands) & ~1u;''',
    '''	uint32_t y0 = s_band_y[k], y1 = s_band_y[k + 1];      /* (mk_ispebands.py) */''')

sub('''	const unsigned k = (unsigned)(uintptr_t)arg;
	uint32_t seen = 0;''', '''	const unsigned k = (unsigned)(uintptr_t)arg;
	uint32_t seen = 0;
	if (k >= ISP_NGOLD) {
		thread_bind_cluster_type(current_thread(), 'E', false);        /* (mk_ispebands.py) a Silver band */
	}''')

sub('''	PE_parse_boot_argn("lv_cam_bands", &s_cam_bands, sizeof(s_cam_bands));
	s_cam_bands = s_cam_bands < 1 ? 1 : s_cam_bands > ISP_NBAND ? ISP_NBAND : s_cam_bands;''',
    '''	PE_parse_boot_argn("lv_cam_bands", &s_cam_bands, sizeof(s_cam_bands));
	s_cam_bands = s_cam_bands < 1 ? 1 : s_cam_bands > ISP_NGOLD ? ISP_NGOLD : s_cam_bands;
	/* lavender (mk_ispebands.py): Silver bands after the Gold ones (only with all four Gold bands) */
	PE_parse_boot_argn("lv_cam_ebands", &s_cam_ebands, sizeof(s_cam_ebands));
	PE_parse_boot_argn("lv_cam_ewt", &s_cam_ewt, sizeof(s_cam_ewt));
	s_cam_ebands = s_cam_bands == ISP_NGOLD && s_cam_ebands <= ISP_NBAND - ISP_NGOLD ? s_cam_ebands : 0;
	s_cam_ewt = s_cam_ewt < 5 ? 5 : s_cam_ewt > 200 ? 200 : s_cam_ewt;
	s_cam_bands += s_cam_ebands;''')

sub('''	s_job.bands = s_band_threads + 1 < s_cam_bands ? s_band_threads + 1 : s_cam_bands;''',
    '''	s_job.bands = s_band_threads + 1 < s_cam_bands ? s_band_threads + 1 : s_cam_bands;
	{
		/* lavender (mk_ispebands.py): rows by weight, Gold bands 100, Silver ones s_cam_ewt; even row counts */
		uint32_t tw = 0, acc = 0;
		for (uint32_t k = 0; k < s_job.bands; k++) {
			tw += k < ISP_NGOLD ? 100 : s_cam_ewt;
		}
		s_band_y[0] = 0;
		for (uint32_t k = 0; k < s_job.bands; k++) {
			acc += k < ISP_NGOLD ? 100 : s_cam_ewt;
			s_band_y[k + 1] = k + 1 == s_job.bands ? H : (uint32_t)((uint64_t)H * acc / tw) & ~1u;
		}
	}''')
open(p, 'w', newline='').write(s)
print('ok')
