r"""lavender: the scaler logs every new kind of transfer and every failure (patch 1427).

The log budget (lv_m2s_log, 20) went to the first transfers of the boot (CollectionsPoster's posters), so the video
recorder's conversions (VideoToolbox: the ISP's 2304x1296 frames into the encoder's 1920x1080 buffers) were never
seen. Now, past the budget, a transfer is still logged when it fails or when its sizes / formats are new (a table
of 32), and a completion asked for without a notification port (the client would wait for ever) is logged. Each
client's open and the first call of each other selector (with its sizes) are logged too: VideoToolbox may use one
we do not know.

usage: python mk_m2slog.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, pairs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (rel, s.count(old), old[:70])
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch('iokit/Kernel/arm/LavenderM2Scaler.cpp', [
('''	if (cb == 0 || fPort == MACH_PORT_NULL) {
		return;
	}
	OSAsyncReference64 ref;''', '''	if (cb == 0 || fPort == MACH_PORT_NULL) {
		/* lavender (mk_m2slog.py): a completion asked for with no port to send it to: the client waits for ever */
		static uint32_t told;
		if (cb != 0 && told++ < 10) {
			LOG("completion for %s (result %#x) dropped: no notification port", fWho, r);
		}
		return;
	}
	OSAsyncReference64 ref;'''),
('''out:
	if (n < s_m2s_log) {''', '''out:
	/* lavender (mk_m2slog.py): past the budget, failures and the first transfer of each kind (sizes, formats) */
	bool newkind = false;
	{
		static uint64_t kinds[32];
		static uint32_t nkinds;
		uint64_t k = (uint64_t)(s.s ? s.s->width : 0) << 52 ^ (uint64_t)(s.s ? s.s->height : 0) << 40 ^
		    (uint64_t)(d.s ? d.s->width : 0) << 28 ^ (uint64_t)(d.s ? d.s->height : 0) << 16 ^
		    (uint64_t)((s.s ? s.s->pixelFormat : 0) ^ (d.s ? d.s->pixelFormat : 0) << 1) & 0xffff;
		uint32_t i = 0;
		while (i < nkinds && kinds[i] != k) {
			i++;
		}
		if (i == nkinds && nkinds < 32) {
			kinds[nkinds++] = k;
			newkind = true;
		}
	}
	if (n < s_m2s_log || r != kIOReturnSuccess || newkind) {'''),
('''	if ((uint32_t)s_m2s_n < s_m2s_log) {
		LOG("open type %u by %s", (unsigned)type, fWho);
	}''', '''	LOG("open type %u by %s", (unsigned)type, fWho);      /* lavender (mk_m2slog.py): always */'''),
('''	default:
		if ((uint32_t)s_m2s_n < s_m2s_log) {
			LOG("sel %u by %s: accepted", selector, fWho);
		}
		return kIOReturnSuccess;''', '''	default:
		/* lavender (mk_m2slog.py): the first call of each selector by each client, with its sizes */
		if (selector < 64 && !(fSelSeen & (1ull << selector))) {
			fSelSeen |= 1ull << selector;
			LOG("sel %u by %s: accepted (scalars in %u out %u, struct in %u out %u, async refs %u)", selector, fWho,
			    args->scalarInputCount, args->scalarOutputCount, args->structureInputSize, args->structureOutputSize,
			    args->asyncReferenceCount);
		}
		return kIOReturnSuccess;'''),
('''	mach_port_t fPort;
	task_t fTask;''', '''	mach_port_t fPort;
	task_t fTask;
	uint64_t fSelSeen;              /* lavender (mk_m2slog.py): selectors logged once */'''),
])
