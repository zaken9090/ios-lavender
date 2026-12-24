"""lavender: the charger's input current follows the kind of adapter.

The PM660's charger takes from USB what USBIN_CURRENT_LIMIT_CFG allows. The boot loader leaves that at 500 mA
with the register as the source, whatever is plugged in, and no driver of this port wrote it: right for a
computer's port, but on a wall adapter the phone got the same 2.5 W - less than iOS uses with the screen on, so
the battery went down while "charging".

The charger finds the adapter's kind by itself (APSD). The battery service, which polls the gauge every 10 s,
now reads that result and writes the limit: a dedicated charger (also a Quick Charge one) lv_chg_dcp mA (1500),
a charging downstream port 1500 mA, a floating or other charger 1000 mA, a computer's port or nothing 500 mA
(what the boot loader left). The charger's own search for what the adapter can give (AICL) stays in charge
below that. With the battery at 42 C or more the limit goes back to 500 mA until it is at 40 C again
(lv_chg_hot, tenths of a degree): nothing else here slows the charge for heat, as Android's thermal engine does.

The write goes through the USB driver's PMIC path (the one lock). lv_chg_icl=0: nothing is written, as before.
Log: "SWEET BATTERY: adapter kind 0x.., input limit A -> B mA", the next poll adds what AICL settled at, and the
five-minute battery line repeats the last adapter (a wall adapter's line can be read after the phone is back
on the computer).

usage: python mk_chgicl.py XNU_TREE   (after mk_haltrestart.py)
"""
import sys


def edit(f, pairs):
    p = sys.argv[1] + f
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (f, s.count(a), a[:80])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


edit('/bsd/dev/sweet_usb.c', [
    ('''static thread_call_t lv_chg_call;
''', '''static thread_call_t lv_chg_call;

/* lavender (mk_chgicl.py): USBIN_CURRENT_LIMIT_CFG, 25 mA a step; called by the battery service's poll */
int lv_chg_icl(unsigned ma);
int
lv_chg_icl(unsigned ma)
{
	uint8_t v = (uint8_t)((ma > 2000 ? 2000 : ma < 100 ? 100 : ma) / 25);

	return spmi_byte(true, 0x1370, &v);
}
'''),
])

edit('/iokit/Kernel/arm/SweetBattery.cpp', [
    ('''extern "C" int sweet_spmi_read(unsigned sid, unsigned addr, uint8_t *out);
''', '''extern "C" int sweet_spmi_read(unsigned sid, unsigned addr, uint8_t *out);
extern "C" int lv_chg_icl(unsigned ma);                 /* bsd/dev/sweet_usb.c (mk_chgicl.py) */
'''),
    ('''	fTenths = ((kelvin4 + 2) / 4 - 273) * 10;
	sweet_batt_tenths_now = fTenths;
	fDesign = 4000;
''', '''	fTenths = ((kelvin4 + 2) / 4 - 273) * 10;
	sweet_batt_tenths_now = fTenths;
	fDesign = 4000;
	static unsigned icl_kind, icl_ma, icl_settled;         /* lavender (mk_chgicl.py): the last adapter */
	{
		static int on = -1;
		static uint32_t dcp = 1500, hot = 420;
		static unsigned cur = 500;              /* what the register holds: the boot loader's 500 mA at first */
		static bool warm, settle;
		uint8_t done = 0, kind = 0, got = 0;

		if (on < 0) {
			on = 1;
			(void)PE_parse_boot_argn("lv_chg_icl", &on, sizeof(on));
			(void)PE_parse_boot_argn("lv_chg_dcp", &dcp, sizeof(dcp));
			(void)PE_parse_boot_argn("lv_chg_hot", &hot, sizeof(hot));
			dcp = dcp < 500 ? 500 : dcp > 2000 ? 2000 : dcp;
		}
		if (on != 0 && lv_pmic_byte(0, 0x1307, &done) == 0 && lv_pmic_byte(0, 0x1308, &kind) == 0) {
			/* APSD: bit 0 a computer's port, 1 other charger, 2 charging downstream port, 3 dedicated charger, 4 floating */
			kind = external && (done & 1u) ? (uint8_t)(kind & 0x1fu) : 0;
			warm = fTenths >= (int)hot || (warm && fTenths > (int)hot - 20);
			const unsigned lim = warm ? 500 : (kind & 0x08u) ? dcp : (kind & 0x04u) ? 1500 : (kind & 0x12u) ? 1000 : 500;
			if (kind != 0 && lv_pmic_byte(0, 0x1607, &got) == 0) {   /* what the charger's own search (AICL) allows now */
				icl_settled = got * 25u;
				if (settle) {
					IOLog("SWEET BATTERY: adapter kind %#x, input limit %u mA: the charger settled at %u mA\\n", icl_kind, icl_ma,
					    icl_settled);
				}
			}
			settle = false;
			if (lim != cur) {
				const int r = lv_chg_icl(lim);
				IOLog("SWEET BATTERY: adapter kind %#x%s, input limit %u -> %u mA: %s (%d)\\n", kind, warm ? ", battery warm" : "",
				    cur, lim, r == 0 ? "set" : "FAILED", r);
				if (r == 0) {
					cur = lim;
					settle = kind != 0;
				}
			}
			if (kind != 0) {
				icl_kind = kind;
				icl_ma = cur;
			}
		}
	}
'''),
    ('''		IOLog("SWEET BATTERY: PM660 %u%% (msoc %u) %d mV %d mA %d.%d C charger %u usb %d\\n", full ? 100 : percent, msoc, mv, -ma,
		    fTenths / 10, fTenths % 10, state, external);
''', '''		IOLog("SWEET BATTERY: PM660 %u%% (msoc %u) %d mV %d mA %d.%d C charger %u usb %d\\n", full ? 100 : percent, msoc, mv, -ma,
		    fTenths / 10, fTenths % 10, state, external);
		if (icl_kind != 0) {                    /* lavender (mk_chgicl.py) */
			IOLog("SWEET BATTERY: last adapter kind %#x, input limit %u mA, settled at %u mA\\n", icl_kind, icl_ma, icl_settled);
		}
'''),
])
print('mk_chgicl: ok')
