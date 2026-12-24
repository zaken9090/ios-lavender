"""lavender: the light and proximity sensor's supply stays on, as under Android.

The sensor hub (the ADSP) finds its sensors anew at every start: for each it asks for the supply, waits the time
the vendor's configuration gives, reads the chip's id once and drops the supply again. For the light/proximity
sensor that wait is 5.7 ms, and its supply is PM660L's L3. Android's device tree marks L3 always-on (it also
feeds the fingerprint reader), so there the hub's votes never switch the rail and the chip is awake long before
it is asked. Here the hub was L3's only voter: the rail really went off and on, and the chip had 5.7 ms from
power-on to answer. It made it on a cool phone and not on a warm one - of 88 boots: battery at 38 C or less 7 of
8 with the sensor, 39 C 3 of 6, 40 C 2 of 11, 41 C and more 0 of 63. Without it iOS has no auto-brightness and
no proximity (the hub's list is fixed at its start; asking again, mk_snshid.py, never brought it back).

Before the ADSP is started the kernel now votes L3 on at 3.0 V, the voltage the hub itself asks for.
lv_sns_rail=0: no vote, as before. The log says "RPM L3 (the light sensor's supply) held on".

usage: python mk_snsrail.py XNU_TREE   (after mk_darkfadepar.py)
"""
import sys


def edit(f, pairs):
    p = sys.argv[1] + f
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (f, s.count(a), a[:80])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


edit('/iokit/Kernel/arm/TopazAudio.cpp', [
    ('''	if (!adsp_load()) {
		goto out;
	}
''', '''	{
		/* lavender (mk_snsrail.py): PM660L L3 held on, as Android's device tree has it; the hub's own votes then
		   never switch the light sensor off and on around its probe */
		uint32_t rail = 1;

		(void)PE_parse_boot_argn("lv_sns_rail", &rail, sizeof(rail));
		if (rail != 0) {
			bool held = topaz_rpm_write(0, 0x626F646Cu, 3, 0x00007675u, 3000000);   /* "ldob" 3: "uv" */

			held &= topaz_rpm_write(0, 0x626F646Cu, 3, 0x6E657773u, 1);             /* "swen" */
			LOG("t=%u.%03u RPM L3 (the light sensor's supply) held on at 3.0 V: %s", T, held ? "OK" : "FAILED");
		}
	}
	if (!adsp_load()) {
		goto out;
	}
'''),
])
print('mk_snsrail: ok')
