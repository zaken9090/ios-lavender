"""lavender: the camera's commands are not all told in the log (patch 1598).

Every command mediaserverd sends to the camera had a line in the kernel's log, and every focus window a second
one. A preview sends some thirty a second; a zoom gesture sends the focus windows anew with every step - 550
lines a second in a manual session (25 thousand of the 67 thousand lines of 15 minutes). A line is not free
(the log's lock, the USB log, the console), and it is paid on mediaserverd's thread in the middle of the
camera's work: in Slo-mo the screen had 42..58 pictures a second for the four seconds of a zoom gesture.

New: of one kind of command four lines a second at most; the first line of the next second says how many were
left out. lv_isp_cmdlog=1: every command, as before (for a look at what iOS sends).

usage: python mk_cmdquiet.py XNU_TREE   (after mk_gpugrade.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new, n in pairs:
        assert s.count(old) == n, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch(tree + '/iokit/Kernel/arm/LavenderIsp.cpp', [(
    '''static IOReturn
isp_command(const char *who, uint64_t uaddr, uint64_t ulen)
{
''',
    '''/*
 * lavender (mk_cmdquiet.py): is this command told in the log? Four of a kind a second; *left: how many of the
 * kind were not told since the last line. lv_isp_cmdlog=1: all of them.
 */
static bool
isp_cmd_say(uint16_t op, uint32_t *left)
{
	static struct {
		uint16_t op;
		uint16_t used;
		uint32_t sec, told, quiet;
	} kind[128];
	static uint32_t all = 2;

	*left = 0;
	if (all == 2) {
		all = 0;
		(void)PE_parse_boot_argn("lv_isp_cmdlog", &all, sizeof(all));
	}
	if (all) {
		return true;
	}
	uint64_t ns = 0;
	absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
	const uint32_t sec = (uint32_t)(ns / 1000000000ull);
	for (unsigned i = 0; i < sizeof(kind) / sizeof(kind[0]); i++) {
		if (!kind[i].used) {
			kind[i].used = 1;
			kind[i].op = op;
		}
		if (kind[i].op != op) {
			continue;
		}
		if (kind[i].sec != sec) {
			kind[i].sec = sec;
			kind[i].told = 0;
		}
		if (kind[i].told >= 4) {
			kind[i].quiet++;
			return false;
		}
		kind[i].told++;
		*left = kind[i].quiet;
		kind[i].quiet = 0;
		return true;
	}
	return false;           /* more kinds than the table has: not told */
}

static IOReturn
isp_command(const char *who, uint64_t uaddr, uint64_t ulen)
{
''', 1), (
    '''	const char *what = "unknown, zeros";
	switch (op) {
	case 0x104:
''',
    '''	const char *what = "unknown, zeros";
	uint32_t left = 0;
	const bool say = isp_cmd_say(op, &left);        /* (mk_cmdquiet.py) */
	switch (op) {
	case 0x104:
''', 1), (
    '''			LOG("AF window %u: %u,%u %ux%u", a1, w[0], w[1], w[2], w[3]);
''',
    '''			if (say) {
				LOG("AF window %u: %u,%u %ux%u", a1, w[0], w[1], w[2], w[3]);
			}
''', 1), (
    '''	LOG("cmd by %s: op %#x len %u args %u %u -> %s", who, op, len, a0, a1, what);
	err = copyout(buf, (user_addr_t)uaddr, len);
''',
    '''	if (say && left != 0) {
		LOG("cmd by %s: op %#x len %u args %u %u -> %s (%u more of the kind not told)", who, op, len, a0, a1, what, left);
	} else if (say) {
		LOG("cmd by %s: op %#x len %u args %u %u -> %s", who, op, len, a0, a1, what);
	}
	err = copyout(buf, (user_addr_t)uaddr, len);
''', 1),
])
print('mk_cmdquiet: ok')
