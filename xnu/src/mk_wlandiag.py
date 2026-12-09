"""lavender: DIAG - finer steps for "which message stops the modem's sleep" (patch 1339).

With lv_wlan_stage=2 (HTC READY taken, nothing sent) the modem keeps shutting down (383 times in 150 s);
with lv_wlan_stage=3 (two HTC connects + SETUP_COMPLETE_EX sent) it never does again. Boot-args:
  lv_wlan_htc     1 = only the first HTC connect is sent, 2 = both connects and no SETUP_COMPLETE_EX,
                  9 (default) = all
  lv_wlan_hostie  mask of copy engines whose HOST_IE (CE + 0x2C) is set to 1 after the rings are programmed
                  (stock enables the copy-complete interrupt of every engine it does not poll); default 0
  lv_wlan_nobdf   1 = no board data and no cal report from the host (the icnss order: the firmware reads
                  its own board file); default 0

usage: python mk_wlandiag.py XNU_TREE   (after mk_wlanceidle.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''/* lavender (mk_wlanraw.py): diagnostics - boot-arg lv_wlan_stage, raw commands from the host */
''', '''/* lavender (mk_wlandiag.py): diagnostics - how far the HTC handshake goes */
static uint32_t
w_htc_steps(void)
{
	static uint32_t st = ~0u;
	if (st == ~0u) {
		st = 9;
		(void)PE_parse_boot_argn("lv_wlan_htc", &st, sizeof(st));
	}
	return st;
}

/* lavender (mk_wlanraw.py): diagnostics - boot-arg lv_wlan_stage, raw commands from the host */
''')

sub('''			if (svc == SVC_HTT_DATA) {
				htt_eid = eid;
				htc_connect(SVC_WMI_CONTROL);
			} else if (svc == SVC_WMI_CONTROL) {
				wmi_eid = eid;
''', '''			if (svc == SVC_HTT_DATA) {
				htt_eid = eid;
				if (w_htc_steps() < 2) {            /* lavender: mk_wlandiag.py */
					LOG("t=%u ms: htc: stopped after the first connect (lv_wlan_htc)", g_ms);
					return;
				}
				htc_connect(SVC_WMI_CONTROL);
			} else if (svc == SVC_WMI_CONTROL) {
				wmi_eid = eid;
				if (w_htc_steps() < 3) {            /* lavender: mk_wlandiag.py */
					LOG("t=%u ms: htc: stopped before SETUP_COMPLETE_EX (lv_wlan_htc)", g_ms);
					return;
				}
''')

sub('''	ce_up = true;
	LOG("t=%u ms: ce: %u rings programmed, rx posted (lv_wlan_ceidle %u)", g_ms, CE_COUNT, ce_idle_mode());
''', '''	{
		/* lavender (mk_wlandiag.py): diagnostics - the copy-complete interrupt enable, as stock leaves it */
		uint32_t ie = 0;
		(void)PE_parse_boot_argn("lv_wlan_hostie", &ie, sizeof(ie));
		for (uint32_t c = 0; c < CE_COUNT; c++) {
			if (ie >> c & 1) {
				ce_wr(c, 0x2C, 1);
			}
		}
		if (ie != 0) {
			LOG("t=%u ms: ce: HOST_IE set on engines %#x (lv_wlan_hostie)", g_ms, ie);
		}
	}
	ce_up = true;
	LOG("t=%u ms: ce: %u rings programmed, rx posted (lv_wlan_ceidle %u)", g_ms, CE_COUNT, ce_idle_mode());
''')

sub('''	if (w_bdf_started || !w_cap_done) {             /* no MSA_READY indication from this firmware (mk_wlfwbdf.py) */
		return;
	}
''', '''	if (w_bdf_started || !w_cap_done) {             /* no MSA_READY indication from this firmware (mk_wlfwbdf.py) */
		return;
	}
	{
		/* lavender (mk_wlandiag.py): diagnostics - the icnss order sends no board data */
		uint32_t no = 0;
		(void)PE_parse_boot_argn("lv_wlan_nobdf", &no, sizeof(no));
		if (no != 0) {
			w_bdf_started = true;
			LOG("t=%u ms: wlfw: no board data from the host (lv_wlan_nobdf), waiting for FW_READY", g_ms);
			w_step = "waiting FW_READY (no bdf)";
			return;
		}
	}
''')
open(path, 'w', newline='\n').write(s)
print('mk_wlandiag: ok')
