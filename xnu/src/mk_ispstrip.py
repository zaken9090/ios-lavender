r"""lavender: the ISP's general processing (selector 41) - video stabilization frames come back (patch 1430).

On D22 the video stabilization node (BWVISNode) has the ISP warp each recorded frame ("strip processing"): H10ISP's
processing session (prepared with ISP command 0x12f) hands every frame to the driver with selector 41, a 0x3b8-byte
request, and waits for a completion. Our ISP answered success and never completed, so every recorded frame stayed
queued with its SecondaryScaler buffer: the pool ran dry within a second, the preview froze, the encoder never got
a frame and no movie was written.

Now the request is served: each output surface gets the centred crop of the input (2304x1296 -> 1920x1080: the
overscan VIS keeps for stabilization; the warp matrices are not applied yet = no stabilization), and the completion
goes to the request's callback with its sequence number (args 0, 0, seq), as H10ISPGeneralProcessFrameReceiver::
FrameDone expects.

Request layout (offsets in the 0x3b8 bytes): +0x8 input IOSurfaceID, +0x34 output count n, +0x38 + 4i output
IOSurfaceIDs, +0x3a0 callback, +0x3a8 refcon, +0x3b0 sequence.

usage: python mk_ispstrip.py XNU_TREE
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


patch('iokit/Kernel/arm/LavenderIsp.cpp', [
('''IOReturn
AppleH10CamInUserClient::externalMethod(uint32_t selector, IOExternalMethodArguments *args,''', '''/*
 * lavender (mk_ispstrip.py): selector 41, the ISP's general processing (video stabilization's per-frame warp):
 * each output gets the centred crop of the input, then the completion (args 0, 0, the request's sequence).
 */
extern "C" void *topaz_gpu_pool_cached(uint64_t pa);    /* TopazAdreno.cpp (mk_fbyuv.py) */
static uint32_t s_strip_n;

static IOReturn
isp_strip(const char *who, IOExternalMethodArguments *args)
{
	const uint8_t *A = (const uint8_t *)args->structureInput;
	uint32_t in_sid, n, seq;
	uint64_t cb, refcon;
	memcpy(&in_sid, A + 0x8, 4);
	memcpy(&n, A + 0x34, 4);
	memcpy(&cb, A + 0x3a0, 8);
	memcpy(&refcon, A + 0x3a8, 8);
	memcpy(&seq, A + 0x3b0, 4);
	n = n > 20 ? 20 : n;
	uint64_t t0 = mach_absolute_time();
	SweetSurface *si = sweet_surface_copy(in_sid);
	const uint8_t *iva = NULL;
	if (si != NULL && si->planeCount >= 2) {
		iva = (const uint8_t *)si->kernelAddress();
		if (si->gpuPool && si->scanoutPhys != 0 && si->memory != NULL && si->memory->getLength() < (1ull << 31)) {
			const uint8_t *c = (const uint8_t *)topaz_gpu_pool_cached(si->scanoutPhys);
			if (c != NULL) {
				sweet_dcache_flush((vm_offset_t)c, (unsigned)si->memory->getLength());    /* invalidated: memory */
				iva = c;
			}
		}
	}
	uint32_t ow0 = 0, oh0 = 0, of0 = 0;
	for (uint32_t i = 0; i < n; i++) {
		uint32_t osid;
		memcpy(&osid, A + 0x38 + 4 * i, 4);
		SweetSurface *so = sweet_surface_copy(osid);
		uint8_t *ova = so != NULL ? (uint8_t *)so->kernelAddress() : NULL;
		if (i == 0 && so != NULL) {
			ow0 = so->width;
			oh0 = so->height;
			of0 = so->pixelFormat;
		}
		if (iva != NULL && ova != NULL && so->planeCount >= 2) {
			uint32_t w = so->width < si->width ? so->width : si->width, h = so->height < si->height ? so->height : si->height;
			uint32_t x0 = ((si->width - w) / 2) & ~1u, y0 = ((si->height - h) / 2) & ~1u;
			for (uint32_t p = 0; p < 2; p++) {
				const struct sweet_surface_plane *ip = &si->planes[p], *op = &so->planes[p];
				uint32_t rows = p == 0 ? h : h / 2, bytes = w & ~1u;    /* 4:2:0 two planes: CbCr rows are w bytes */
				for (uint32_t y = 0; y < rows; y++) {
					memcpy(ova + op->offset + (uint64_t)y * op->bytesPerRow,
					    iva + ip->offset + (uint64_t)(y + (p == 0 ? y0 : y0 / 2)) * ip->bytesPerRow + x0, bytes);
				}
			}
			sweet_dcache_flush((vm_offset_t)ova, (unsigned)so->allocSize);
			sweet_surface_touch(so);
		}
		OSSafeReleaseNULL(so);
	}
	uint32_t iw = si != NULL ? si->width : 0, ih = si != NULL ? si->height : 0;
	OSSafeReleaseNULL(si);
	IOReturn r = kIOReturnNotReady;
	if (args->asyncWakePort != MACH_PORT_NULL && cb != 0) {
		OSAsyncReference64 ref;
		bzero(ref, sizeof(ref));
		memcpy(ref, args->asyncReference, sizeof(uint64_t) * (args->asyncReferenceCount < kOSAsyncRef64Count ?
		    args->asyncReferenceCount : kOSAsyncRef64Count));
		ref[kIOAsyncCalloutFuncIndex] = (io_user_reference_t)cb;
		ref[kIOAsyncCalloutRefconIndex] = (io_user_reference_t)refcon;
		io_user_reference_t a[3] = { 0, 0, seq };
		r = isp_send_async(ref, a, 3);
	}
	uint32_t k = ++s_strip_n;
	static uint32_t s_strip_t30;
	if (k <= 10 || k % 30 == 0 || r != kIOReturnSuccess) {
		uint64_t ns;
		absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
		uint32_t now = isp_ms(), per = k % 30 == 0 && s_strip_t30 != 0 ? (now - s_strip_t30) / 30 : 0;
		if (k % 30 == 0) {
			s_strip_t30 = now;
		}
		LOG("t=%u strip %u by %s: seq %u input %u %ux%u -> %u outputs (first %ux%u '%c%c%c%c'), %s -> %#x in %llu us"
		    " (%u ms apart over the last 30)", now,
		    k, who, seq, in_sid, iw, ih, n, ow0, oh0, (of0 >> 24) & 0xff, (of0 >> 16) & 0xff, (of0 >> 8) & 0xff, of0 & 0xff,
		    args->asyncWakePort != MACH_PORT_NULL ? "async" : "no port", r, ns / 1000, per);
	}
	return kIOReturnSuccess;
}

IOReturn
AppleH10CamInUserClient::externalMethod(uint32_t selector, IOExternalMethodArguments *args,'''),
('''	if (selector == 6 && args->asyncWakePort != MACH_PORT_NULL) {
		isp_take_buffers(fWho, args);
	}''', '''	if (selector == 6 && args->asyncWakePort != MACH_PORT_NULL) {
		isp_take_buffers(fWho, args);
	}
	if (selector == 41 && args->structureInput != NULL && args->structureInputSize >= 0x3b8) {
		return isp_strip(fWho, args);           /* (mk_ispstrip.py) */
	}'''),
])
