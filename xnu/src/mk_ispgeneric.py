"""lavender: ISP general processing requests (selector 42) are answered at once (patch 1465).

H10ISP's general process-frame receiver keeps every selector-42 request in a queue until the kernel's async
completion comes back (callback at +0x460, refcon at +0x468, sequence at +0x470 of the 0x478-byte request).
Session invalidate (a Camera mode switch: the inference node is released) waits in stopReceive until that queue is
empty, polling 1 ms at a time for up to ~2 s, holding the lock the completion needs. Our kernel returned success
for selector 42 and never completed it: every mode switch waited the full ~2 s on a black preview.

Now each selector-42 request is completed at once (result success, args 0, 0, sequence), as selector 41 already is
(mk_ispstrip.py). The first few are logged ("LV ISP: general request").

usage: python mk_ispgeneric.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()

old = '''	if (selector == 41 && args->structureInput != NULL && args->structureInputSize >= 0x3b8) {
		return isp_strip(fWho, args);           /* (mk_ispstrip.py) */
	}'''
assert s.count(old) == 1
s = s.replace(old, old + '''
	/* (mk_ispgeneric.py) a general processing request: complete it, or the session's stop waits ~2 s for it */
	if (selector == 42 && args->structureInput != NULL && args->structureInputSize >= 0x478) {
		const uint8_t *A = (const uint8_t *)args->structureInput;
		uint64_t cb, refcon;
		uint32_t seq;
		memcpy(&cb, A + 0x460, 8);
		memcpy(&refcon, A + 0x468, 8);
		memcpy(&seq, A + 0x470, 4);
		static uint32_t s_gen_n;
		IOReturn r = kIOReturnSuccess;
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
		if (++s_gen_n <= 8 || s_gen_n % 300 == 0) {
			LOG("t=%u general request %u by %s: seq %u, %s -> %#x", isp_ms(), s_gen_n, fWho, seq,
			    args->asyncWakePort != MACH_PORT_NULL ? "completed" : "no port", r);
		}
		return kIOReturnSuccess;
	}''')
open(p, 'w', newline='\n').write(s)
print('mk_ispgeneric: ok')
