"""lavender: the copy engines of the WLAN block are left idle, so the firmware and the modem can sleep (patch 1338).

Once the WLAN firmware is in mission mode the modem DSP never shut down again (RPM master stats, `mss A N` of
the LVM line; ~130 mW idle), while Android on the same phone has it asleep 91 % of the time with Wi-Fi on.
The driver polls the copy engines and never wrote their interrupt status: HOST_IS (CE + 0x30) read 1
("copy complete" pending) on every engine that had carried a message (run ce1: CE0-CE4), and an engine
with nothing pending is in low power - reading CE5 hung the whole phone. qcacld writes HOST_IS = 1 at every
service of an engine (ce_per_engine_service) and writes the destination write index through the always-on
shadow registers, so nothing is pending and no engine register is touched while idle.

Boot-arg lv_wlan_ceidle (bits, default below):
  1  receive engines: HOST_IS cleared when a message is taken (before and after the service, as qcacld)
  2  send engines: HOST_IS cleared when the engine's read index (in the RRI table in memory) has moved
  4  the destination write index goes through the shadow register (0x32000 + 4 * (12 + engine)) for the
     engines of the shadow list sent in wlan_cfg (1, 2, 8-11); engine 5 has none and keeps the direct write
  8  MISC_IS (CE + 0x38) written too (diagnostics)
An engine register is only written right after proof that the engine just worked (a new descriptor or a moved
read index): an idle engine may be unclocked.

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
''', '''/* lavender (mk_wlanceidle.py): boot-arg lv_wlan_ceidle; nothing left pending on an idle engine */
#define CE_HOST_IS          0x30
#define CE_MISC_IS          0x38
static uint32_t ce_is_clears;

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
	if (ce_idle_mode() & 8) {
		ce_wr(c, CE_MISC_IS, 1);
	}
	ce_is_clears++;
}

static void
ce_dst_index(uint32_t c)
{
	const uint32_t shadowed = 1u << 1 | 1u << 2 | 1u << 8 | 1u << 9 | 1u << 10 | 1u << 11;
	if ((ce_idle_mode() & 4) && (shadowed >> c & 1)) {
		*(volatile uint32_t *)(ce_shadow + 4 * (12 + c)) = ce[c].dst_wr;
	} else {
		ce_wr(c, DR_WR_IDX, ce[c].dst_wr);
	}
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
			s->dst[slot].nbytes = 0;
			s->dst_sw = (slot + 1) & (s->dst_n - 1);
			s->rx++;
			htc_rx(c, s->rx_buf + (slot % RX_POST) * RX_BUF_SIZE, n);
			ce_post(c);
			mb();
			ce_wr(c, DR_WR_IDX, s->dst_wr);
			any = true;
		}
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
			s->dst[slot].nbytes = 0;
			s->dst_sw = (slot + 1) & (s->dst_n - 1);
			s->rx++;
			htc_rx(c, s->rx_buf + (slot % RX_POST) * RX_BUF_SIZE, n);
			ce_post(c);
			mb();
			ce_dst_index(c);
			any = true;
		}
		if (got && (ce_idle_mode() & 1) && ce_up) {
			ce_is_clear(c);                     /* the index first, this last */
		}
''')

sub('''	ce_up = true;
	LOG("t=%u ms: ce: %u rings programmed, rx posted", g_ms, CE_COUNT);
''', '''	ce_up = true;
	LOG("t=%u ms: ce: %u rings programmed, rx posted (lv_wlan_ceidle %u)", g_ms, CE_COUNT, ce_idle_mode());
''')
open(path, 'w', newline='\n').write(s)
print('mk_wlanceidle: ok')
