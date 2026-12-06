"""lavender: the headphone jack state reaches iOS (patch 1280, AUDIO-PLAN A7/A11).

TopazAudio's MBHC poller (mk_jack.py) calls lv_ioa2_jack(1) when a plug is in and typed, lv_ioa2_jack(0) when it is
removed. LavenderIOAudio2 keeps the notification port the HAL registers (IOConnectSetNotificationPort, type 0,
docs/IOAUDIO2-ABI.md section 4), republishes the "Codec" properties with the new jack value and sends the HAL a
'cval' notification for control 4 (the 'jack' control); the Codec output route follows (headphones / earpiece).
lv_jack_fake (mk_codecout.py) still forces the jack in and then wins over the detector.
lv_codec_out defaults to 1 from here (the Codec output: Receiver + headphones); lv_jack_sim=N flips the jack every N s (test).

usage: python mk_jackhal.py XNU_TREE   (after mk_codecplay.py)
"""
import sys

tree = sys.argv[1]
pa = f'{tree}/iokit/Kernel/arm/TopazAudio.cpp'
pb = f'{tree}/iokit/Kernel/arm/LavenderIOAudio2.cpp'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


# ---- LavenderIOAudio2
s = open(pb, newline='').read()
sub('''#include <pexpert/pexpert.h>
''', '''#include <pexpert/pexpert.h>
#include <mach/message.h>
extern "C" mach_msg_return_t mach_msg_send_from_kernel_with_options(mach_msg_header_t *msg, mach_msg_size_t send_size,
    mach_msg_option_t option, mach_msg_timeout_t timeout_val);                     /* mk_jackhal.py */
extern "C" void iokit_release_port_send(mach_port_t port);
''')
sub('''static uint32_t a2_jack;                /* mk_codecout.py: headphone jack control value */''',
    '''static uint32_t a2_jack;                /* mk_codecout.py: headphone jack control value */
static bool a2_jack_fake;               /* mk_jackhal.py: lv_jack_fake given - the detector does not change it */''')
sub('''	void cdcRoute();                /* mk_codecplay.py: tell TopazAudio where the output plays and how loud */''',
    '''	void cdcRoute();                /* mk_codecplay.py: tell TopazAudio where the output plays and how loud */
	mach_port_t nport;              /* mk_jackhal.py: the HAL's notification port (send right, ours) */
	void notify(uint32_t object, uint32_t type, uint32_t value);''')
sub('''IOReturn
IOAudio2Device::startIO()''', '''/* mk_jackhal.py: one IOAudio2Notification {object ID, type, payload[6]} to the HAL (value at +8) */
void
IOAudio2Device::notify(uint32_t object, uint32_t type, uint32_t value)
{
	struct {
		mach_msg_header_t h;
		uint32_t reserved, count;
		uint32_t object, type, payload[6];
	} m;
	bzero(&m, sizeof(m));
	IOLockLock(lock);
	if (nport == MACH_PORT_NULL) {
		IOLockUnlock(lock);
		LOG("%s: no notification port - %c%c%c%c for %u not sent", uid, type >> 24, type >> 16 & 0xFF, type >> 8 & 0xFF,
		    type & 0xFF, object);
		return;
	}
	m.h.msgh_bits = MACH_MSGH_BITS(MACH_MSG_TYPE_COPY_SEND, 0);
	m.h.msgh_size = sizeof(m);
	m.h.msgh_remote_port = nport;
	m.h.msgh_local_port = MACH_PORT_NULL;
	m.count = 1;
	m.object = object;
	m.type = type;
	m.payload[0] = value;
	mach_msg_return_t r = mach_msg_send_from_kernel_with_options(&m.h, sizeof(m), MACH_SEND_TIMEOUT, 0);
	IOLockUnlock(lock);
	LOG("%s: notification %c%c%c%c object %u value %u -> %#x", uid, type >> 24, type >> 16 & 0xFF, type >> 8 & 0xFF,
	    type & 0xFF, object, value, r);
}

IOReturn
IOAudio2Device::startIO()''')
# the port: kept per device, released when replaced or when the client goes
sub('''IOAudio2DeviceUserClient::registerNotificationPort(mach_port_t, UInt32, io_user_reference_t)
{
	return kIOReturnSuccess;
}''', '''IOAudio2DeviceUserClient::registerNotificationPort(mach_port_t port, UInt32 type, io_user_reference_t)
{
	if (dev == NULL || type != 0) {
		if (port != MACH_PORT_NULL) {
			iokit_release_port_send(port);
		}
		return kIOReturnSuccess;
	}
	IOLockLock(dev->lock);
	mach_port_t old = dev->nport;
	dev->nport = port;
	IOLockUnlock(dev->lock);
	if (old != MACH_PORT_NULL) {
		iokit_release_port_send(old);
	}
	LOG("%s: notification port %s", dev->uid, port != MACH_PORT_NULL ? "set" : "cleared");
	return kIOReturnSuccess;
}

/* mk_jackhal.py: the jack from TopazAudio's MBHC poller */
static IOAudio2Device *a2_codec;

extern "C" void
lv_ioa2_jack(uint32_t in)
{
	in = in != 0;
	if (a2_jack_fake || in == a2_jack) {
		return;
	}
	a2_jack = in;
	IOAudio2Device *d = a2_codec;
	LOG("headphone jack %s%s", in ? "in" : "out", d == NULL || !d->duplex ? " (no Codec output published)" : "");
	if (d == NULL || !d->duplex) {
		return;
	}
	d->publish(d);                                  /* the registry's control value, for a HAL that re-reads */
	d->notify(4, 0x6376616c /* 'cval' */, in);
	d->cdcRoute();
}''')
sub('''	if (started && dev != NULL) {
		dev->stopIO();
	}
	started = false;''', '''	if (started && dev != NULL) {
		dev->stopIO();
	}
	started = false;
	if (dev != NULL) {                              /* mk_jackhal.py: drop the HAL's port */
		IOLockLock(dev->lock);
		mach_port_t old = dev->nport;
		dev->nport = MACH_PORT_NULL;
		IOLockUnlock(dev->lock);
		if (old != MACH_PORT_NULL) {
			iokit_release_port_send(old);
		}
	}''')
sub('''	d->registerService();
	return true;
}''', '''	d->registerService();
	if (duplex) {
		a2_codec = d;                           /* mk_jackhal.py */
	}
	return true;
}''')
sub('''		(void)PE_parse_boot_argn("lv_jack_fake", &a2_jack, sizeof(a2_jack));''',
    '''		(void)PE_parse_boot_argn("lv_jack_fake", &a2_jack, sizeof(a2_jack));
		a2_jack_fake = a2_jack != 0;
		a2_jack = a2_jack != 0;''')
# the Codec output (Receiver + headphones) is on by default now; lv_codec_out=0 leaves "Codec" input only
sub('''		uint32_t out = 0;
		(void)PE_parse_boot_argn("lv_codec_out", &out, sizeof(out));''', '''		uint32_t out = 1;
		(void)PE_parse_boot_argn("lv_codec_out", &out, sizeof(out));''')
open(pb, 'w', newline='\n').write(s)

# ---- TopazAudio: the poller tells IOAudio2
s = open(pa, newline='').read()
sub('''static void
jk_regs(const char *when)''', '''extern "C" void lv_ioa2_jack(uint32_t in);      /* LavenderIOAudio2.cpp (mk_jackhal.py) */

static void
jk_regs(const char *when)''')
sub('''			LOG("LVJACK: removed (%s)", jk_kinds[jk_kind]);''', '''			LOG("LVJACK: removed (%s)", jk_kinds[jk_kind]);
			lv_ioa2_jack(0);''')
sub('''		LOG("LVJACK: plugged: %s (elect %02x, btn %02x, rt %02x)", jk_kinds[jk_kind], e & 0xFF, b & 0xFF, rt);''',
    '''		LOG("LVJACK: plugged: %s (elect %02x, btn %02x, rt %02x)", jk_kinds[jk_kind], e & 0xFF, b & 0xFF, rt);
		lv_ioa2_jack(1);''')
# lv_jack_sim=N (test, default 0): from 90 s after boot the jack iOS sees flips every N seconds, real plug or not
sub('''jk_poll(void)
{
	static bool started;
	uint32_t on = 1;
	if (jk_dead || ms() < jk_next) {''', '''jk_poll(void)
{
	static bool started;
	uint32_t on = 1;
	static uint32_t sim = ~0u, sim_in;
	static uint64_t sim_next;
	if (sim == ~0u) {
		sim = 0;
		(void)PE_parse_boot_argn("lv_jack_sim", &sim, sizeof(sim));
		sim_next = 90000;
	}
	if (sim != 0 && ms() >= sim_next) {
		sim_next = ms() + sim * 1000ull;
		sim_in ^= 1;
		LOG("LVJACK: simulated %s (lv_jack_sim)", sim_in ? "plug in" : "removal");
		lv_ioa2_jack(sim_in);
	}
	if (jk_dead || ms() < jk_next) {''')
open(pa, 'w', newline='\n').write(s)
print('ok')
