"""lavender: DRAM clock down while the display is off (patch 1269).

lv_ddr_khz (1804800 by default in the boot scripts) is a one-shot RPM active-set vote for the DRAM clock
("clk2" 0): it held 1804 MHz with the screen off too. Measured on battery, screen off: 386 mA at 1804 MHz,
350 mA with lv_ddr_khz=547200 for the whole boot; with the panel asleep (lv_panel_sleep=3) 284 mA at 1804, 267 at 547,
249 at 200 MHz while off. Now display off votes lv_ddr_off_khz (default 200000; 0 =
leave the clock alone) and display on votes lv_ddr_khz again, through topaz_rpm_write() (the RPM lock).
Only when lv_ddr_khz is set (no vote of ours at all otherwise). "LVDDR screen off/on: N kHz -> acked".

usage: python mk_ddrscreen.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))


R = f'{tree}/iokit/Kernel/arm/TopazRpm.cpp'
patch(R, '''extern "C" void
lavender_perf_start(void)
{''', '''/* lavender (mk_ddrscreen.py): the DRAM vote follows the display: lv_ddr_off_khz while off, lv_ddr_khz while on */
extern "C" void
lavender_ddr_screen(bool on)
{
	uint32_t khz = 0, off_khz = 200000;
	PE_parse_boot_argn("lv_ddr_khz", &khz, sizeof(khz));
	PE_parse_boot_argn("lv_ddr_off_khz", &off_khz, sizeof(off_khz));
	if (khz == 0 || off_khz == 0) {
		return;
	}
	uint32_t want = on ? khz : off_khz;
	bool ok = topaz_rpm_write(0, RPM_MEM_CLK, 0, RPM_KEY_KHZ, want);
	LOG("LVDDR screen %s: %u kHz -> %s", on ? "on" : "off", want, ok ? "acked" : "FAILED");
}

extern "C" void
lavender_perf_start(void)
{''')
patch(R, '''#else
extern "C" bool topaz_rpm_write(uint32_t, uint32_t, uint32_t, uint32_t, uint32_t) { return false; }
#endif''', '''#else
extern "C" bool topaz_rpm_write(uint32_t, uint32_t, uint32_t, uint32_t, uint32_t) { return false; }
extern "C" void lavender_ddr_screen(bool) {}
#endif''')

F = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
patch(F, '''OSDefineMetaClassAndStructors(AppleARMBacklight, IOService);
''', '''OSDefineMetaClassAndStructors(AppleARMBacklight, IOService);
extern "C" void lavender_ddr_screen(bool on);  /* lavender: mk_ddrscreen.py (TopazRpm.cpp) */
''')
patch(F, '''			if (changed && (fFB->fDsi != NULL || fFB->fWled)) {
				if (off) {
					fFB->setPanelOn(false);
				} else {
					fFB->setPanelOn(true);''', '''			if (changed && (fFB->fDsi != NULL || fFB->fWled)) {
				if (off) {
					fFB->setPanelOn(false);
					lavender_ddr_screen(false);     /* lavender: mk_ddrscreen.py */
				} else {
					lavender_ddr_screen(true);
					fFB->setPanelOn(true);''')
print('ok')
