r"""lavender: the phone as an iPhone on the cable, step 1 - Apple's USB multiplexer (patch 1353).

A PC talks to an iPhone through one vendor interface (class 0xff, subclass 0xfe, protocol 2): the USB
multiplexer. The host opens TCP-like connections to ports of the phone through it - lockdownd on 62078
first, then the services lockdownd starts (file transfer, install, syslog, ...). The phone had only the
kernel-log interface.

New, with lv_usb_mux=1 (default 0 for now: the descriptors change, and the test loop hangs on them):
  bsd/dev/sweet_usb.c   a second interface, bulk OUT 0x02 / IN 0x82, WinUSB by itself like the first one
                        (Microsoft OS 2.0 function subsets; DeviceInterfaceGUID ...4453; product id 0x0006
                        so Windows reads the new descriptors). One multiplexer packet per transfer.
  bsd/dev/sweet_mux.c   the device side of the protocol as usbmuxd's device.c speaks it: version 2
                        (16-byte header, magic 0xfeedface), SETUP, and TCP packets (SYN -> a kernel
                        socket to 127.0.0.1:port, SYN|ACK when it is connected, ACK + data both ways with
                        the window = room in a 64 KiB buffer per connection, RST = closed). 16 connections.
                        Port 7 is answered by the multiplexer itself: every byte comes back (a test).
Also here: every TRB of the driver got a cache line of its own. Two TRBs in one line lose a received
packet when the other one is written at that moment (the echo test: 4 KB of 2 MB missing); the log
interface had the same fault for its commands.

Lines "LV MUX: ...": a host session, every connection with its port and byte counts when it closes.

The PC side for tests is tools/lvmux.py (a usbmuxd for this interface). The Apple product id (so that Apple's
own software on a PC takes the phone) is a later step.

usage: python mk_usbmux.py XNU_TREE   (after mk_orientts.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


def carray(name, data, note):
    rows = []
    for i in range(0, len(data), 16):
        rows.append('\t' + ' '.join('0x%02x,' % b for b in data[i:i + 16]))
    return '/* %s */\nstatic const uint8_t %s[%d] = {\n%s\n};\n' % (note, name, len(data), '\n'.join(rows))


def u16(v):
    return [v & 0xff, v >> 8]


def utf16(text):
    out = []
    for ch in text:
        out += [ord(ch), 0]
    return out


def function_subset(first, guid):
    name = utf16('DeviceInterfaceGUIDs\0')
    value = utf16(guid + '\0\0')
    compat = u16(20) + u16(3) + list(b'WINUSB\0\0') + [0] * 8
    prop = u16(10 + len(name) + len(value)) + u16(4) + u16(7) + u16(len(name)) + name + u16(len(value)) + value
    body = compat + prop
    return u16(8) + u16(2) + [first, 0] + u16(8 + len(body)) + body


funcs = function_subset(0, '{7B1E8D2A-5C3F-4E6B-9A1D-4C41564E4452}') + function_subset(1, '{7B1E8D2A-5C3F-4E6B-9A1D-4C41564E4453}')
conf = u16(8) + u16(1) + [0, 0] + u16(8 + len(funcs)) + funcs
msos = u16(10) + u16(0) + [0, 0, 3, 6] + u16(10 + len(conf)) + conf
dev = [0x12, 0x01, 0x01, 0x02, 0x00, 0x00, 0x00, 0x40, 0x09, 0x12, 0x06, 0x00, 0x00, 0x01, 0x01, 0x02, 0x03, 0x01]
cfg = ([0x09, 0x02] + u16(55) + [0x02, 0x01, 0x00, 0x80, 0xfa] +
       [0x09, 0x04, 0x00, 0x00, 0x02, 0xff, 0x00, 0x00, 0x00, 0x07, 0x05, 0x81, 0x02, 0x00, 0x02, 0x00,
        0x07, 0x05, 0x01, 0x02, 0x00, 0x02, 0x00] +
       [0x09, 0x04, 0x01, 0x00, 0x02, 0xff, 0xfe, 0x02, 0x00, 0x07, 0x05, 0x82, 0x02, 0x00, 0x02, 0x00,
        0x07, 0x05, 0x02, 0x02, 0x00, 0x02, 0x00])
assert len(cfg) == 55
bos = ([0x05, 0x0f, 0x21, 0x00, 0x01, 0x1c, 0x10, 0x05, 0x00, 0xdf, 0x60, 0xdd, 0xd8, 0x89, 0x45, 0xc7,
        0x4c, 0x9c, 0xd2, 0x65, 0x9d, 0x9e, 0x64, 0x8a, 0x9f, 0x00, 0x00, 0x03, 0x06] + u16(len(msos)) + [0x20, 0x00])
assert len(bos) == 33 and len(msos) < 500

arrays = (carray('um_dev_desc', dev, 'lavender (mk_usbmux.py), lv_usb_mux=1: product id 0x0006, two interfaces') +
          carray('um_cfg_desc', cfg, 'the log interface as before, then the multiplexer: class 0xff / 0xfe / 2, bulk IN 0x82 and OUT 0x02') +
          carray('um_bos_desc', bos, 'BOS for the set below') +
          carray('um_msos_desc', msos, 'Microsoft OS 2.0 set, a function subset per interface: WINUSB, GUIDs ...4452 and ...4453'))

patch(f'{tree}/bsd/dev/sweet_usb.c', [(
    r'''#define UD_TRB_IN       0x1010          /* ep0 IN TRB */
#define UD_TRB_RX       0x1020          /* bulk OUT TRB */
#define UD_TRB_TX       0x1030          /* bulk IN TRB */
''',
    r'''/* lavender (mk_usbmux.py): every TRB in a cache line of its own. They shared one: writing the IN TRB and
 * cleaning that line to memory put the old copy of the OUT TRB back over what the controller had just
 * written there (the received length), and the packet was taken as empty - one in 200 under load. */
#define UD_TRB_IN       0x1380          /* ep0 IN TRB */
#define UD_TRB_RX       0x1300          /* bulk OUT TRB */
#define UD_TRB_TX       0x1340          /* bulk IN TRB */
'''), (
    r'''	uint32_t    resource[4];        /* transfer resource index per physical endpoint */''',
    r'''	uint32_t    resource[6];        /* transfer resource index per physical endpoint */'''), (
    r'''	if (ud_epcmd(ep, DEPCMD_STARTTRANSFER, (uint32_t)(tpa >> 32), (uint32_t)tpa, 0) == 0 && ep < 4) {''',
    r'''	if (ud_epcmd(ep, DEPCMD_STARTTRANSFER, (uint32_t)(tpa >> 32), (uint32_t)tpa, 0) == 0 && ep < 6) {'''), (
    r'''static const char *const ud_strings[] = {''',
    arrays + r'''
/* lavender (mk_usbmux.py): the multiplexer's endpoints (bsd/dev/sweet_mux.c does the protocol) */
#define EP_MRX          4               /* 0x02 bulk OUT */
#define EP_MTX          5               /* 0x82 bulk IN */
#define UD_TRB_MRX      0x1080          /* (a cache line each, like the others now) */
#define UD_TRB_MTX      0x10c0
#define UM_RX           0x00000         /* its own DMA area: one packet from the host, */
#define UM_RX_SIZE      0x10000
#define UM_TX           0x10000         /* one for the host */
#define UM_TX_SIZE      0x04000
#define UM_SIZE         0x14000
extern void lv_mux_start(void);
extern uint32_t lv_mux_rx_room(void);
extern void lv_mux_rx(const uint8_t *data, uint32_t len);
extern uint32_t lv_mux_tx(uint8_t *out, uint32_t max);
extern void lv_mux_host_gone(void);
void sweet_usb_kick(void);
static uint32_t ud_mux_on;              /* lv_usb_mux */
static vm_offset_t um_va;
static uint64_t um_pa;
static bool um_rx_armed, um_tx_busy;

static const char *const ud_strings[] = {'''), (
    r'''			memcpy(data, ud_msos_desc, sizeof(ud_msos_desc));
			n = sizeof(ud_msos_desc);
''',
    r'''			if (ud_mux_on) {        /* lavender (mk_usbmux.py) */
				memcpy(data, um_msos_desc, sizeof(um_msos_desc));
				n = sizeof(um_msos_desc);
			} else {
				memcpy(data, ud_msos_desc, sizeof(ud_msos_desc));
				n = sizeof(ud_msos_desc);
			}
'''), (
    r'''		case 1: memcpy(data, ud_dev_desc, sizeof(ud_dev_desc)); n = sizeof(ud_dev_desc); break;
		case 2: memcpy(data, ud_cfg_desc, sizeof(ud_cfg_desc)); n = sizeof(ud_cfg_desc); break;
''',
    r'''		case 1:                 /* lavender (mk_usbmux.py): the other set with lv_usb_mux=1, here and below */
			n = ud_mux_on ? sizeof(um_dev_desc) : sizeof(ud_dev_desc);
			memcpy(data, ud_mux_on ? um_dev_desc : ud_dev_desc, n);
			break;
		case 2:
			n = ud_mux_on ? sizeof(um_cfg_desc) : sizeof(ud_cfg_desc);
			memcpy(data, ud_mux_on ? um_cfg_desc : ud_cfg_desc, n);
			break;
'''), (
    r'''		case 15: memcpy(data, ud_bos_desc, sizeof(ud_bos_desc)); n = sizeof(ud_bos_desc); break;
''',
    r'''		case 15: memcpy(data, ud_mux_on ? um_bos_desc : ud_bos_desc, sizeof(ud_bos_desc)); n = sizeof(ud_bos_desc); break;
'''), (
    r'''	dwc_wr(DALEPENA, dwc_rd(DALEPENA) | (1u << EP_RX) | (1u << EP_TX));
	ud.configured = true;
''',
    r'''	dwc_wr(DALEPENA, dwc_rd(DALEPENA) | (1u << EP_RX) | (1u << EP_TX));
	if (ud_mux_on) {                /* lavender (mk_usbmux.py): the multiplexer's pair, FIFO 2 for its IN side */
		if (ud_epcmd(EP_MRX, DEPCMD_SETEPCONFIG, (2u << 1) | (512u << 3), (1u << 8) | ((uint32_t)EP_MRX << 25), 0) ||
		    ud_epcmd(EP_MRX, DEPCMD_SETTRANSFRESOURCE, 1, 0, 0) ||
		    ud_epcmd(EP_MTX, DEPCMD_SETEPCONFIG, (2u << 1) | (512u << 3) | (2u << 17), (1u << 8) | ((uint32_t)EP_MTX << 25), 0) ||
		    ud_epcmd(EP_MTX, DEPCMD_SETTRANSFRESOURCE, 1, 0, 0)) {
			printf("LV USB: multiplexer endpoint setup failed\n");
			ud_mux_on = 0;
		} else {
			dwc_wr(DALEPENA, dwc_rd(DALEPENA) | (1u << EP_MRX) | (1u << EP_MTX));
			um_rx_armed = um_tx_busy = false;
			printf("LV USB: multiplexer endpoints on (TX FIFO 2: 0x%08x)\n", dwc_rd(0xc308));
		}
	}
	ud.configured = true;
'''), (
    r'''	dwc_wr(DALEPENA, 0x3);
	ud.configured = false;
''',
    r'''	if (ud_mux_on) {                /* lavender (mk_usbmux.py) */
		for (unsigned ep = EP_MRX; ep <= EP_MTX; ep++) {
			dwc_wr(DEPCMD(ep), DEPCMD_ENDTRANSFER | DEPCMD_HIPRI_FORCERM | (ud.resource[ep] << 16) | DEPCMD_CMDACT);
			for (int i = 0; i < 1000 && (dwc_rd(DEPCMD(ep)) & DEPCMD_CMDACT); i++) {
				delay(1);
			}
		}
		um_rx_armed = um_tx_busy = false;
		lv_mux_host_gone();
	}
	dwc_wr(DALEPENA, 0x3);
	ud.configured = false;
'''), (
    r'''static void
ud_event(uint32_t ev)
{''',
    r'''/* lavender (mk_usbmux.py): one packet in from the host when sweet_mux.c has room, one out when it has one */
static void
ud_mux_pump(void)
{
	if (!ud_mux_on || !ud.configured || um_va == 0) {
		return;
	}
	if (!um_rx_armed && lv_mux_rx_room()) {
		um_rx_armed = true;
		flush_dcache64((addr64_t)(um_pa + UM_RX), UM_RX_SIZE, TRUE);
		ud_start_trb_pa(EP_MRX, UD_TRB_MRX, um_pa + UM_RX, UM_RX_SIZE, TRBCTL_NORMAL);
	}
	if (!um_tx_busy) {
		uint32_t n = lv_mux_tx((uint8_t *)(um_va + UM_TX), UM_TX_SIZE);
		if (n != 0) {
			um_tx_busy = true;
			flush_dcache64((addr64_t)(um_pa + UM_TX), n, TRUE);
			ud_start_trb_pa(EP_MTX, UD_TRB_MTX, um_pa + UM_TX, n, TRBCTL_NORMAL);
		}
	}
}

static void
ud_event(uint32_t ev)
{'''), (
    r'''	if (ep > 1) {
		return;
	}
	/*
	 * Control transfers:''',
    r'''	if (ep == EP_MRX || ep == EP_MTX) {     /* lavender (mk_usbmux.py) */
		if (type == 1 && ep == EP_MTX) {
			um_tx_busy = false;
		} else if (type == 1) {
			volatile uint32_t *t = (volatile uint32_t *)(ud.dma + UD_TRB_MRX);
			ud_sync(UD_TRB_MRX, 16);
			uint32_t left = t[2] & 0xffffff, len = left <= UM_RX_SIZE ? UM_RX_SIZE - left : 0;
			if (len != 0) {
				flush_dcache64((addr64_t)(um_pa + UM_RX), len, TRUE);
				lv_mux_rx((const uint8_t *)(um_va + UM_RX), len);
			}
			um_rx_armed = false;
		}
		return;
	}
	if (ep > 1) {
		return;
	}
	/*
	 * Control transfers:'''), (
    r'''		ud_where = 2;
		ud_tx_log();
''',
    r'''		ud_where = 2;
		ud_tx_log();
		ud_mux_pump();                          /* lavender (mk_usbmux.py) */
'''), (
    r'''		ud_irq_pending = 0;
		if (ud_irq_mode == 2''',
    r'''		ud_irq_pending = 0;
		ud_kick = 0;                            /* lavender (mk_usbmux.py) */
		if (ud_irq_mode == 2'''), (
    r'''	if (ud_irq_pending != 0) {
		(void)clear_wait(current_thread(), THREAD_AWAKENED);''',
    r'''	if (ud_irq_pending != 0 || ud_kick != 0) {      /* (mk_usbmux.py: or the multiplexer has something) */
		(void)clear_wait(current_thread(), THREAD_AWAKENED);'''), (
    r'''static uint32_t ud_irq_mode = 2, ud_irq_ms = 5, ud_irqs, ud_irq_miss, ud_irq_empty, ud_irq_tries;
''',
    r'''static uint32_t ud_irq_mode = 2, ud_irq_ms = 5, ud_irqs, ud_irq_miss, ud_irq_empty, ud_irq_tries;
static volatile uint32_t ud_kick;       /* lavender (mk_usbmux.py): work for the thread that is not an interrupt */

void
sweet_usb_kick(void)
{
	ud_kick = 1;
	if (ud_irq_mode == 1) {
		thread_wakeup_prim((event_t)&ud_irq_mode, FALSE, THREAD_AWAKENED);
	}
}
'''), (
    r'''	ud.dma_pa = ptoa_64(pn);
''',
    r'''	ud.dma_pa = ptoa_64(pn);
	/* lavender (mk_usbmux.py): the multiplexer's interface only when asked for */
	(void)PE_parse_boot_argn("lv_usb_mux", &ud_mux_on, sizeof(ud_mux_on));
	if (ud_mux_on) {
		ppnum_t mpn = 0;
		if (kmem_alloc_contig(kernel_map, &um_va, UM_SIZE, PAGE_MASK, 0, 0,
		    KMA_DATA | KMA_ZERO | KMA_PERMANENT, VM_KERN_MEMORY_IOKIT) == KERN_SUCCESS) {
			mpn = pmap_find_phys(kernel_pmap, (addr64_t)um_va);
		}
		if (mpn == 0) {
			printf("LV USB: no memory for the multiplexer: only the log interface\n");
			ud_mux_on = 0;
		} else {
			um_pa = ptoa_64(mpn);
			lv_mux_start();
			printf("LV USB: two interfaces: the log and Apple's multiplexer (lv_usb_mux)\n");
		}
	}
''')])

patch(f'{tree}/bsd/conf/files', [(
    'bsd/dev/sweet_usb.c			standard\n',
    'bsd/dev/sweet_usb.c			standard\nbsd/dev/sweet_mux.c			standard\n')])

open(f'{tree}/bsd/dev/sweet_mux.c', 'w', newline='').write(r'''/*
 * lavender (xnu/src/mk_usbmux.py): the device side of Apple's USB multiplexer.
 *
 * The host (usbmuxd, Apple Mobile Device Service, tools/lvmux.py) sends one packet per USB transfer on the
 * multiplexer interface (sweet_usb.c hands them over and takes ours):
 *   header   be32 protocol, be32 length of the whole packet; from version 2 on also be32 0xfeedface,
 *            be16 the sender's packet count, be16 the last count it saw from the other side
 *   0 VERSION  be32 major, minor, 0: the host's first packet (8-byte header); answered with 2.0
 *   2 SETUP    one byte from the host after that; nothing to answer
 *   6 TCP      a TCP header (ports, seq, ack, flags, window >> 8) and data. SYN from the host opens a
 *              connection to a port of the phone: here a kernel socket to 127.0.0.1. SYN|ACK when it is
 *              connected, RST when it is not; then ACK packets with data both ways; RST closes.
 * Every connection has a 64 KiB buffer for what the host sent and the socket has not taken yet; the
 * window we tell the host is the room in it. Towards the host a connection stops reading its socket
 * while the host has not acknowledged 128 KiB (the window usbmuxd announces).
 */
#if defined(ARM64_BOARD_CONFIG_SWEET)
#include <sys/param.h>
#include <sys/systm.h>
#include <sys/errno.h>
#include <sys/socket.h>
#include <sys/kpi_socket.h>
#include <netinet/in.h>
#include <kern/locks.h>
#include <kern/thread.h>
#include <kern/sched_prim.h>
#include <kern/clock.h>
#include <kern/kalloc.h>
#include <pexpert/pexpert.h>

extern void thread_set_thread_name(struct thread *th, const char *name);
extern void sweet_usb_kick(void);               /* bsd/dev/sweet_usb.c */
void lv_mux_start(void);
uint32_t lv_mux_rx_room(void);
void lv_mux_rx(const uint8_t *data, uint32_t len);
uint32_t lv_mux_tx(uint8_t *out, uint32_t max);
void lv_mux_host_gone(void);

#define MUX_VERSION     0
#define MUX_CONTROL     1
#define MUX_SETUP       2
#define MUX_TCP         6
#define MUX_RING        0x40000u        /* bytes queued each way */
#define MUX_PKT_MAX     0x10000u        /* one packet from the host */
#define MUX_CONNS       16
#define MUX_INBUF       0x10000u        /* per connection: from the host, not yet in the socket */
#define MUX_CHUNK       8000u           /* data in one packet to the host */
#define MUX_ECHO_PORT   7
#define MUX_F_SYN       0x02
#define MUX_F_RST       0x04
#define MUX_F_ACK       0x10

struct mux_ring {
	uint8_t  *buf;
	uint32_t head, used;            /* records: the length (4 bytes, host order), then the bytes */
};
struct mux_conn {
	int       state;                /* 0 free, 1 connecting, 2 open */
	uint16_t  hport, dport;
	socket_t  so;
	uint32_t  seq, ack;             /* our next byte, the host's next byte */
	uint32_t  host_acked, host_win;
	uint8_t   *in;
	uint32_t  in_len, in_off;
	int       carry;                /* a byte held back so that no packet is a multiple of 512 long */
	bool      echo;                 /* port 7: answered here, every byte goes back (a test of the cable path) */
	bool      ack_owed;
	uint64_t  t0, to_dev, to_host;
};

static LCK_GRP_DECLARE(mux_grp, "lv_mux");
static LCK_MTX_DECLARE(mux_mtx, &mux_grp);
static struct mux_ring mux_rxq, mux_txq;
static struct mux_conn mux_conn[MUX_CONNS];
static volatile uint32_t mux_wake, mux_gone;
static bool mux_v2;
static uint16_t mux_tx_seq, mux_rx_seq = 0xffff;
static uint32_t mux_said, mux_drops, mux_active;

static inline uint32_t
be32(const uint8_t *p)
{
	return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

static inline uint16_t
be16(const uint8_t *p)
{
	return (uint16_t)(p[0] << 8 | p[1]);
}

static inline void
put32(uint8_t *p, uint32_t v)
{
	p[0] = (uint8_t)(v >> 24); p[1] = (uint8_t)(v >> 16); p[2] = (uint8_t)(v >> 8); p[3] = (uint8_t)v;
}

static inline void
put16(uint8_t *p, uint16_t v)
{
	p[0] = (uint8_t)(v >> 8); p[1] = (uint8_t)v;
}

static void
ring_in(struct mux_ring *r, const void *src, uint32_t n)
{
	uint32_t at = (r->head + r->used) % MUX_RING, first = MUX_RING - at;

	first = first > n ? n : first;
	memcpy(r->buf + at, src, first);
	memcpy(r->buf, (const uint8_t *)src + first, n - first);
	r->used += n;
}

static void
ring_out(struct mux_ring *r, void *dst, uint32_t n)
{
	uint32_t first = MUX_RING - r->head;

	first = first > n ? n : first;
	if (dst != NULL) {
		memcpy(dst, r->buf + r->head, first);
		memcpy((uint8_t *)dst + first, r->buf, n - first);
	}
	r->head = (r->head + n) % MUX_RING;
	r->used -= n;
}

/* with mux_mtx held: one record of two parts, or nothing */
static bool
ring_put(struct mux_ring *r, const void *a, uint32_t alen, const void *b, uint32_t blen)
{
	uint32_t len = alen + blen;

	if (r->buf == NULL || MUX_RING - r->used < len + 4) {
		return false;
	}
	ring_in(r, &len, 4);
	ring_in(r, a, alen);
	if (blen != 0) {
		ring_in(r, b, blen);
	}
	return true;
}

/* with mux_mtx held */
static uint32_t
ring_get(struct mux_ring *r, uint8_t *out, uint32_t max)
{
	uint32_t len = 0;

	if (r->used < 4) {
		return 0;
	}
	ring_out(r, &len, 4);
	if (len > max || len > r->used) {
		ring_out(r, NULL, len > r->used ? r->used : len);
		return 0;
	}
	ring_out(r, out, len);
	return len;
}

static void
mux_kick(void)
{
	mux_wake = 1;
	thread_wakeup((event_t)&mux_wake);
}

/* sweet_usb.c's thread: is there room for one more packet from the host? */
uint32_t
lv_mux_rx_room(void)
{
	lck_mtx_lock(&mux_mtx);
	uint32_t ok = mux_rxq.buf != NULL && MUX_RING - mux_rxq.used >= MUX_PKT_MAX + 4;
	lck_mtx_unlock(&mux_mtx);
	return ok;
}

void
lv_mux_rx(const uint8_t *data, uint32_t len)
{
	lck_mtx_lock(&mux_mtx);
	(void)ring_put(&mux_rxq, data, len, NULL, 0);
	lck_mtx_unlock(&mux_mtx);
	mux_kick();
}

/* sweet_usb.c's thread: the next packet for the host, 0 when there is none */
uint32_t
lv_mux_tx(uint8_t *out, uint32_t max)
{
	lck_mtx_lock(&mux_mtx);
	uint32_t n = ring_get(&mux_txq, out, max);
	lck_mtx_unlock(&mux_mtx);
	if (n != 0) {
		mux_kick();
	}
	return n;
}

/* bus reset or unplugged */
void
lv_mux_host_gone(void)
{
	mux_gone = 1;
	mux_kick();
}

static bool
mux_tx_room(void)
{
	lck_mtx_lock(&mux_mtx);
	bool ok = MUX_RING - mux_txq.used >= 4 * (MUX_CHUNK + 64);
	lck_mtx_unlock(&mux_mtx);
	return ok;
}

static bool
mux_emit(uint32_t proto, const uint8_t *hdr, uint32_t hlen, const uint8_t *data, uint32_t dlen)
{
	uint8_t rec[16 + 20];
	uint32_t ml = (mux_v2 && proto != MUX_VERSION) ? 16 : 8;

	if (hlen > 20) {
		return false;
	}
	put32(rec, proto);
	put32(rec + 4, ml + hlen + dlen);
	if (ml == 16) {
		put32(rec + 8, 0xfeedface);
		put16(rec + 12, mux_tx_seq++);
		put16(rec + 14, mux_rx_seq);
	}
	memcpy(rec + ml, hdr, hlen);
	lck_mtx_lock(&mux_mtx);
	bool ok = ring_put(&mux_txq, rec, ml + hlen, data, dlen);
	lck_mtx_unlock(&mux_mtx);
	if (ok) {
		sweet_usb_kick();
	} else {
		mux_drops++;
	}
	return ok;
}

static bool
mux_tcp_raw(uint16_t dport, uint16_t hport, uint32_t seq, uint32_t ack, uint8_t flags, uint32_t room,
    const uint8_t *data, uint32_t len)
{
	uint8_t th[20];
	uint32_t win = room >> 8;

	put16(th, dport);
	put16(th + 2, hport);
	put32(th + 4, seq);
	put32(th + 8, ack);
	th[12] = 5 << 4;
	th[13] = flags;
	put16(th + 14, (uint16_t)(win > 0xffff ? 0xffff : win));
	put16(th + 16, 0);
	put16(th + 18, 0);
	return mux_emit(MUX_TCP, th, sizeof(th), data, len);
}

static bool
mux_tcp(struct mux_conn *c, uint8_t flags, const uint8_t *data, uint32_t len)
{
	return mux_tcp_raw(c->dport, c->hport, c->seq, c->ack, flags, MUX_INBUF - c->in_len, data, len);
}

static uint64_t
mux_ms_since(uint64_t t0)
{
	uint64_t ns = 0;

	absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	return ns / NSEC_PER_MSEC;
}

static void
mux_close(struct mux_conn *c, const char *why)
{
	if (c->so != NULL) {
		(void)sock_shutdown(c->so, SHUT_RDWR);
		sock_close(c->so);
	}
	if (c->in != NULL) {
		kfree_data(c->in, MUX_INBUF);
	}
	if (mux_said < 200) {
		mux_said++;
		printf("LV MUX: port %u (host %u) closed, %s: %llu bytes to the phone, %llu to the host, %llu ms\n", c->dport,
		    c->hport, why, c->to_dev, c->to_host, mux_ms_since(c->t0));
	}
	bzero(c, sizeof(*c));
	if (mux_active != 0) {
		mux_active--;
	}
}

static void
mux_drop_all(const char *why)
{
	for (unsigned i = 0; i < MUX_CONNS; i++) {
		if (mux_conn[i].state != 0) {
			mux_close(&mux_conn[i], why);
		}
	}
}

/* a socket has something: any thread, the socket locked */
static void
mux_upcall(socket_t so __unused, void *cookie __unused, int waitf __unused)
{
	mux_kick();
}

static void
mux_open(uint16_t hport, uint16_t dport, uint32_t seq, uint32_t win)
{
	struct mux_conn *c = NULL;
	struct sockaddr_in sin;
	errno_t e;

	for (unsigned i = 0; i < MUX_CONNS && c == NULL; i++) {
		c = mux_conn[i].state == 0 ? &mux_conn[i] : NULL;
	}
	if (c == NULL) {
		(void)mux_tcp_raw(dport, hport, 0, seq + 1, MUX_F_RST, 0, NULL, 0);
		printf("LV MUX: port %u refused: %u connections already\n", dport, MUX_CONNS);
		return;
	}
	bzero(c, sizeof(*c));
	c->hport = hport;
	c->dport = dport;
	c->ack = seq + 1;
	c->host_win = win != 0 ? win : 0x20000;
	c->carry = -1;
	c->t0 = mach_absolute_time();
	c->in = kalloc_data(MUX_INBUF, Z_WAITOK);
	if (dport == MUX_ECHO_PORT && c->in != NULL) {
		c->echo = true;
		c->state = 2;
		mux_active++;
		(void)mux_tcp(c, MUX_F_SYN | MUX_F_ACK, NULL, 0);
		c->seq++;
		return;
	}
	e = c->in != NULL ? sock_socket(PF_INET, SOCK_STREAM, IPPROTO_TCP, mux_upcall, NULL, &c->so) : ENOMEM;
	if (e == 0) {
		bzero(&sin, sizeof(sin));
		sin.sin_len = sizeof(sin);
		sin.sin_family = AF_INET;
		sin.sin_port = htons(dport);
		sin.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
		e = sock_connect(c->so, (const struct sockaddr *)&sin, MSG_DONTWAIT);
	}
	c->state = 1;
	mux_active++;
	if (e != 0 && e != EINPROGRESS) {
		(void)mux_tcp(c, MUX_F_RST, NULL, 0);
		printf("LV MUX: port %u: no socket (%d)\n", dport, e);
		mux_close(c, "refused");
	}
}

/* one packet from the host */
static void
mux_input(const uint8_t *pkt, uint32_t n)
{
	if (n < 8 || be32(pkt + 4) != n) {
		if (mux_said < 200) {
			mux_said++;
			printf("LV MUX: a packet of %u bytes that says %u: dropped\n", n, n >= 8 ? be32(pkt + 4) : 0);
		}
		return;
	}
	uint32_t proto = be32(pkt);
	if (proto == MUX_VERSION && n >= 20) {
		uint8_t vh[12];
		mux_drop_all("a new host session");
		printf("LV MUX: the host speaks version %u.%u: answered 2.0\n", be32(pkt + 8), be32(pkt + 12));
		put32(vh, 2);
		put32(vh + 4, 0);
		put32(vh + 8, 0);
		(void)mux_emit(MUX_VERSION, vh, sizeof(vh), NULL, 0);
		mux_v2 = true;
		mux_tx_seq = 0;
		mux_rx_seq = 0xffff;
		return;
	}
	uint32_t hl = mux_v2 ? 16 : 8;
	if (n < hl) {
		return;
	}
	if (mux_v2) {
		mux_rx_seq = be16(pkt + 12);
	}
	if (proto != MUX_TCP || n < hl + 20) {
		return;                         /* SETUP, CONTROL: nothing to do */
	}
	const uint8_t *th = pkt + hl;
	uint16_t hport = be16(th), dport = be16(th + 2);
	uint32_t seq = be32(th + 4), ack = be32(th + 8), off = (uint32_t)(th[12] >> 4) * 4, win = (uint32_t)be16(th + 14) << 8;
	uint8_t flags = th[13];
	if (off < 20 || hl + off > n) {
		return;
	}
	const uint8_t *data = th + off;
	uint32_t len = n - hl - off;
	struct mux_conn *c = NULL;
	for (unsigned i = 0; i < MUX_CONNS && c == NULL; i++) {
		c = (mux_conn[i].state != 0 && mux_conn[i].hport == hport && mux_conn[i].dport == dport) ? &mux_conn[i] : NULL;
	}
	if (flags & MUX_F_RST) {
		if (c != NULL) {
			mux_close(c, "by the host");
		}
		return;
	}
	if (flags == MUX_F_SYN) {
		if (c != NULL) {
			mux_close(c, "opened again");
		}
		mux_open(hport, dport, seq, win);
		return;
	}
	if (c == NULL) {
		(void)mux_tcp_raw(dport, hport, ack, seq + len, MUX_F_RST, 0, NULL, 0);
		return;
	}
	c->host_acked = ack;
	c->host_win = win != 0 ? win : c->host_win;
	if (len != 0 && c->state == 2) {
		if (c->in_off != 0) {
			memmove(c->in, c->in + c->in_off, c->in_len - c->in_off);
			c->in_len -= c->in_off;
			c->in_off = 0;
		}
		if (c->in_len + len > MUX_INBUF) {
			(void)mux_tcp(c, MUX_F_RST, NULL, 0);
			mux_close(c, "more than the window");
			return;
		}
		memcpy(c->in + c->in_len, data, len);
		c->in_len += len;
		c->ack += len;
		c->ack_owed = true;
	}
}

/* true when something moved */
static bool
mux_service(struct mux_conn *c, uint8_t *buf)
{
	bool moved = false;

	if (c->state == 1) {
		int err = 0, len = sizeof(err);
		if (sock_isconnected(c->so)) {
			c->state = 2;
			(void)mux_tcp(c, MUX_F_SYN | MUX_F_ACK, NULL, 0);
			c->seq++;
			return true;
		}
		(void)sock_getsockopt(c->so, SOL_SOCKET, SO_ERROR, &err, &len);
		if (err != 0 || mux_ms_since(c->t0) > 5000) {
			(void)mux_tcp(c, MUX_F_RST, NULL, 0);
			mux_close(c, err != 0 ? "nobody listens there" : "no answer in 5 s");
			return true;
		}
		return false;
	}
	if (c->state != 2) {
		return false;
	}
	if (c->echo) {
		while (c->in_off < c->in_len && mux_tx_room() && c->seq - c->host_acked < c->host_win) {
			uint32_t n = c->in_len - c->in_off;
			n = n > MUX_CHUNK ? MUX_CHUNK : n;
			if (n > 1 && ((mux_v2 ? 16u : 8u) + 20 + n) % 512 == 0) {
				n--;
			}
			(void)mux_tcp(c, MUX_F_ACK, c->in + c->in_off, n);
			c->in_off += n;
			c->seq += n;
			c->to_dev += n;
			c->to_host += n;
			c->ack_owed = false;
			moved = true;
		}
		if (c->in_off != 0 && c->in_off == c->in_len) {
			c->in_off = c->in_len = 0;
			c->ack_owed = true;
		}
		if (c->ack_owed && mux_tx_room()) {
			c->ack_owed = false;
			(void)mux_tcp(c, MUX_F_ACK, NULL, 0);
			moved = true;
		}
		return moved;
	}
	/* the host's bytes into the socket */
	while (c->in_off < c->in_len) {
		struct iovec iov = { .iov_base = c->in + c->in_off, .iov_len = c->in_len - c->in_off };
		struct msghdr msg = { .msg_iov = &iov, .msg_iovlen = 1 };
		size_t sent = 0;
		errno_t e = sock_send(c->so, &msg, MSG_DONTWAIT, &sent);
		if (sent != 0) {
			c->in_off += (uint32_t)sent;
			c->to_dev += sent;
			moved = true;
		}
		if (e == EWOULDBLOCK || (e == 0 && sent == 0)) {
			break;
		}
		if (e != 0) {
			(void)mux_tcp(c, MUX_F_RST, NULL, 0);
			mux_close(c, "the socket takes no more");
			return true;
		}
	}
	if (c->in_off != 0 && c->in_off == c->in_len) {
		c->in_off = c->in_len = 0;
		c->ack_owed = true;             /* the window is open again */
	}
	if (!mux_tx_room()) {
		return moved;
	}
	if (c->ack_owed) {
		c->ack_owed = false;
		(void)mux_tcp(c, MUX_F_ACK, NULL, 0);
		moved = true;
	}
	/* the socket's bytes to the host */
	if (c->seq - c->host_acked < c->host_win) {
		uint32_t have = 0;
		if (c->carry >= 0) {
			buf[0] = (uint8_t)c->carry;
			c->carry = -1;
			have = 1;
		}
		struct iovec iov = { .iov_base = buf + have, .iov_len = MUX_CHUNK - have };
		struct msghdr msg = { .msg_iov = &iov, .msg_iovlen = 1 };
		size_t got = 0;
		errno_t e = sock_receive(c->so, &msg, MSG_DONTWAIT, &got);
		bool end = (e == 0 && got == 0) || (e != 0 && e != EWOULDBLOCK);
		uint32_t n = have + (uint32_t)got;
		if (!end && n > 1 && ((mux_v2 ? 16u : 8u) + 20 + n) % 512 == 0) {
			c->carry = buf[--n];
		}
		if (n != 0) {
			(void)mux_tcp(c, MUX_F_ACK, buf, n);
			c->seq += n;
			c->to_host += n;
			moved = true;
		}
		if (end) {
			(void)mux_tcp(c, MUX_F_RST, NULL, 0);
			mux_close(c, e == 0 ? "by the phone" : "socket error");
			return true;
		}
	}
	return moved;
}

static void
mux_thread(void *arg __unused, wait_result_t wr __unused)
{
	static uint8_t pkt[MUX_PKT_MAX], buf[MUX_CHUNK];

	for (;;) {
		bool busy = false;

		mux_wake = 0;
		if (mux_gone != 0) {
			mux_gone = 0;
			lck_mtx_lock(&mux_mtx);
			mux_rxq.head = mux_rxq.used = 0;
			mux_txq.head = mux_txq.used = 0;
			lck_mtx_unlock(&mux_mtx);
			if (mux_v2) {
				printf("LV MUX: the host is gone (%u packets had no room so far)\n", mux_drops);
			}
			mux_drop_all("the host is gone");
			mux_v2 = false;
		}
		for (;;) {
			lck_mtx_lock(&mux_mtx);
			uint32_t n = ring_get(&mux_rxq, pkt, sizeof(pkt));
			lck_mtx_unlock(&mux_mtx);
			if (n == 0) {
				break;
			}
			sweet_usb_kick();               /* room for the next one */
			mux_input(pkt, n);
			busy = true;
		}
		for (unsigned i = 0; i < MUX_CONNS; i++) {
			if (mux_conn[i].state != 0 && mux_service(&mux_conn[i], buf)) {
				busy = true;
			}
		}
		if (!busy) {
			uint64_t deadline;
			clock_interval_to_deadline(mux_active != 0 ? 20 : 5000, NSEC_PER_MSEC, &deadline);
			(void)assert_wait_deadline((event_t)&mux_wake, THREAD_UNINT, deadline);
			if (mux_wake != 0) {
				(void)clear_wait(current_thread(), THREAD_AWAKENED);
			} else {
				thread_block(THREAD_CONTINUE_NULL);
			}
		}
	}
}

void
lv_mux_start(void)
{
	thread_t thread;

	mux_rxq.buf = kalloc_data(MUX_RING, Z_WAITOK);
	mux_txq.buf = kalloc_data(MUX_RING, Z_WAITOK);
	if (mux_rxq.buf == NULL || mux_txq.buf == NULL) {
		mux_rxq.buf = NULL;
		printf("LV MUX: no memory\n");
		return;
	}
	if (kernel_thread_start(mux_thread, NULL, &thread) == KERN_SUCCESS) {
		thread_set_thread_name(thread, "lv_mux");
		thread_deallocate(thread);
	}
}
#endif /* ARM64_BOARD_CONFIG_SWEET */
''')
print('mk_usbmux: ok')
