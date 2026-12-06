"""lavender: lv:chg off [SECONDS] / lv:chg on over USB - charging input suspended for power measurements (patch 1264).

On the PC cable the battery current the gauge reports is the charger's input minus what the phone
uses, so idle power could not be compared between runs (the charge current moves with the battery
voltage). "lv:chg off N" sets USBIN_SUSPEND (PM660 SMB2 charger, USBIN_CMD_IL 0x1340 bit 0, as Linux
smblib_set_usb_suspend) so the phone runs from its battery while USB data goes on; after N seconds
(default 900, at most 3600) the input comes back by itself, "lv:chg on" brings it back at once.
The write goes through spmi_update() under the SPMI lock (the only PMIC write path).
A line "LV CHG: usbin suspend 1 (cmd_il 0x..): 0".

usage: python mk_lvchg.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


U = f'{tree}/bsd/dev/sweet_usb.c'
patch(U, '''#include <kern/clock.h>
''', '''#include <kern/clock.h>
#include <kern/thread_call.h>           /* lavender (mk_lvchg.py) */
''')
patch(U, '''/* lavender: lv:peek HEXADDR [N], lv:pmic HEXADDR [N] (xnu/src/mk_metrics.py) */
''', '''/* lavender (mk_lvchg.py): the charging input on or off; off comes back by itself after a while */
#define LV_USBIN_CMD_IL         0x1340u         /* PM660 SID 0: USBIN_CMD_IL, bit 0 USBIN_SUSPEND */
static thread_call_t lv_chg_call;

static void
lv_chg_set(bool suspend)
{
	int r = spmi_update(LV_USBIN_CMD_IL, 0x01, suspend ? 0x01 : 0x00);
	uint8_t v = 0;
	(void)spmi_byte(false, LV_USBIN_CMD_IL, &v);
	printf("LV CHG: usbin suspend %d (cmd_il %#x): %d\\n", suspend ? 1 : 0, v, r);
}

static void
lv_chg_back(thread_call_param_t p0 __unused, thread_call_param_t p1 __unused)
{
	lv_chg_set(false);
}

static void
ud_chg(const char *arg)
{
	if (lv_chg_call == NULL) {
		lv_chg_call = thread_call_allocate(lv_chg_back, NULL);
	}
	if (strncmp(arg, "on", 2) == 0) {
		if (lv_chg_call != NULL) {
			thread_call_cancel(lv_chg_call);
		}
		lv_chg_set(false);
		return;
	}
	if (strncmp(arg, "off", 3) != 0 || lv_chg_call == NULL) {
		printf("LV USB: lv:chg off [SECONDS] | lv:chg on\\n");
		return;
	}
	int secs = 900;
	(void)ud_numbers(arg + 3, &secs, 1);
	if (secs < 10 || secs > 3600) {
		secs = 900;
	}
	uint64_t deadline;
	clock_interval_to_deadline((uint32_t)secs, NSEC_PER_SEC, &deadline);
	thread_call_enter_delayed(lv_chg_call, deadline);
	lv_chg_set(true);
	printf("LV CHG: charging input back in %d s\\n", secs);
}

/* lavender: lv:peek HEXADDR [N], lv:pmic HEXADDR [N] (xnu/src/mk_metrics.py) */
''')
patch(U, '''	} else if (strncmp(cmd, "lv:pmic ", 8) == 0) {
		ud_peek(cmd + 8, true);
''', '''	} else if (strncmp(cmd, "lv:pmic ", 8) == 0) {
		ud_peek(cmd + 8, true);
	} else if (strncmp(cmd, "lv:chg ", 7) == 0) {
		ud_chg(cmd + 7);                /* (mk_lvchg.py) */
''')
print('ok')
