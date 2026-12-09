"""lavender: the copy engines' interrupts as stock leaves them, so the modem can sleep with Wi-Fi on (patch 1338).

Once the host had sent one message to the WLAN firmware the modem DSP never shut down again (RPM master
stats, `mss A N` of the LVM line: N stuck; ~130 mW in idle), while Android on the same phone has it asleep
91 % of the time with Wi-Fi on. Steps (lv_wlan_stage / lv_wlan_htc of the diagnostic kernels): HTC READY taken
and nothing sent - 383 shutdowns in 150 s; one HTC connect sent - none.

The driver polls the engines and had left their host interrupts off (HOST_IE, CE + 0x2C = 0) and the status
uncleared (HOST_IS, CE + 0x30 = 1). Stock (qcacld ce_per_engine_service, ath10k_ce_enable_interrupts) enables
"copy complete" on every engine it does not poll and writes HOST_IS = 1 at every service. Measured, 75 s runs,
link joined:
    HOST_IE on 0-3, 9-11 and HOST_IS cleared      144-187 shutdowns   (ie1, ie3)
    HOST_IE on, HOST_IS never cleared             stuck               (ie2)
    HOST_IE only on the receive engines           stuck               (ie4)
    HOST_IS cleared, HOST_IE off                  stuck               (ci1, ci3)
The interrupt lines themselves stay masked at the GIC: the driver still polls.

Boot-arg lv_wlan_ceidle (bits, default 7; 0 = as before):
  1  receive engines: HOST_IS cleared when a message is taken (before and after the service, as qcacld)
  2  send engines: HOST_IS cleared when the engine's read index (in the RRI table in memory) has moved
  4  HOST_IE = 1 on engines 0-3 and 9-11 after the rings are programmed (4 is polled by stock too)
An engine register is only written right after proof that the engine just worked (a new descriptor or a moved
read index): an idle engine may be unclocked (a host read of one hung the phone twice).

Tried and removed (no effect on the shutdown count): the destination write index through the shadow
registers (0x32000 + 4 * (12 + engine)), MISC_IS (CE + 0x38) written too.

usage: python mk_wlanceidle.py XNU_TREE   (after mk_wlanraw.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()

DEFAULT = 7


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	uint32_t src_n, dst_n, src_wr, dst_wr, dst_sw;
''', '''	uint32_t src_n, dst_n, src_wr, dst_wr, dst_sw;
	uint32_t src_seen;                          /* lavender (mk_wlanceidle.py): the read index last seen */
''')

sub('''static void
ce_post(uint32_t c)
{
''', '''/* lavender (mk_wlanceidle.py): boot-arg lv_wlan_ceidle; the host interrupts as stock leaves them */
#define CE_HOST_IE          0x2C
#define CE_HOST_IS          0x30
#define CE_HOST_IE_ENGINES  0xE0Fu              /* 0-3, 9-11: the ones stock does not poll */

static uint32_t
ce_idle_mode(void)
{
	static uint32_t m = ~0u;
	if (m == ~0u) {
		m = ''' + str(DEFAULT) + ''';
		(void)PE_parse_boot_argn("lv_wlan_ceidle", &m, sizeof(m));
	}
	return m;
}

/* only right after the engine worked: an idle engine may be unclocked */
static void
ce_is_clear(uint32_t c)
{
	ce_wr(c, CE_HOST_IS, 1);                    /* copy complete */
}

static void
ce_post(uint32_t c)
{
''')

sub('''		ce[c].src_n = ce_attr[c].src_n ? pow2(ce_attr[c].src_n) : 0;
''', '''		ce[c].src_n = ce_attr[c].src_n ? pow2(ce_attr[c].src_n) : 0;
		ce[c].src_seen = 0;                     /* lavender: mk_wlanceidle.py */
''')

sub('''		struct ce_state *s = &ce[c];
		if (!ce_host_rx(c)) {
			continue;
		}
		for (int k = 0; k < 16; k++) {
			uint32_t slot = s->dst_sw, n = s->dst[slot].nbytes;
			if (n == 0) {
				break;
			}
			mb();                               /* payload after the descriptor */
''', '''		struct ce_state *s = &ce[c];
		if (ce_host_tx(c) && (ce_idle_mode() & 2)) {        /* lavender: mk_wlanceidle.py */
			uint32_t sw = ce_rri[c] & 0xFFFF;
			if (sw != s->src_seen) {
				ce_is_clear(c);
				s->src_seen = ce_rri[c] & 0xFFFF;
			}
		}
		if (!ce_host_rx(c)) {
			continue;
		}
		bool got = false;
		for (int k = 0; k < 16; k++) {
			uint32_t slot = s->dst_sw, n = s->dst[slot].nbytes;
			if (n == 0) {
				break;
			}
			if (!got && (ce_idle_mode() & 1)) {
				ce_is_clear(c);                 /* lavender (mk_wlanceidle.py): as ce_per_engine_service */
			}
			got = true;
			mb();                               /* payload after the descriptor */
''')

sub('''			ce_wr(c, DR_WR_IDX, s->dst_wr);
			any = true;
		}
''', '''			ce_wr(c, DR_WR_IDX, s->dst_wr);
			any = true;
		}
		if (got && (ce_idle_mode() & 1) && ce_up) {
			ce_is_clear(c);                     /* lavender (mk_wlanceidle.py): the index first, this last */
		}
''')

sub('''	ce_up = true;
	LOG("t=%u ms: ce: %u rings programmed, rx posted", g_ms, CE_COUNT);
''', '''	if (ce_idle_mode() & 4) {                   /* lavender (mk_wlanceidle.py): as ath10k_ce_enable_interrupts */
		for (uint32_t c = 0; c < CE_COUNT; c++) {
			if (CE_HOST_IE_ENGINES >> c & 1) {
				ce_wr(c, CE_HOST_IE, 1);
			}
		}
	}
	ce_up = true;
	LOG("t=%u ms: ce: %u rings programmed, rx posted (lv_wlan_ceidle %u)", g_ms, CE_COUNT, ce_idle_mode());
''')
open(path, 'w', newline='\n').write(s)
print('mk_wlanceidle: ok')
