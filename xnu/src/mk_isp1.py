r"""lavender: camera, stage 4 start - an AppleH10CamIn service that writes down what iOS asks (patch 1377, DIAG).

iOS's camera stack (mediaserverd -> CMCapture -> the H10ISP.mediacapture plugin) waits for an IOService of class
AppleH10CamIn (an IOServiceMatched notification) and talks to it through a user client: about 90 selectors -
open, power, firmware load, version, channel count, module parameters, a command channel for the ISP firmware
(which also lights the torch), start/stop, asynchronous buffers. The kext (isp,t8015) never loads on lavender,
so nothing arrives, and CMCapture's flashlight server never answers (SpringBoard waits forever once
MobileGestalt says the phone has a flash: tools/adtflash.py).

With lv_isp=1 the kernel publishes a service of that name whose user client answers every call with success
and zeroed outputs, and logs it: "LV ISP: open type T by NAME", "LV ISP: sel S scalars in N [..] struct in N
[first bytes] out scalars N struct N" (the first lv_isp_log calls, default 300). That is the map for the
answers to write next. Default off: nothing changes without the boot-arg.

usage: python mk_isp1.py XNU_TREE   (after mk_torch.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


open(f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp', 'w', newline='\n').write(r'''/*
 * lavender (xnu/src/mk_isp1.py): AppleH10CamIn for iOS's camera stack, stage 4 start - every user-client call
 * written down and answered with success (lv_isp=1).
 */
#include <IOKit/IOLib.h>
#include <IOKit/IOService.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IOKitKeys.h>
#include <IOKit/IOPlatformExpert.h>
#include <kern/clock.h>
#include <pexpert/pexpert.h>
#include <sys/param.h>
#include <libkern/OSAtomic.h>

extern "C" int proc_selfname(char *buf, int size);
extern "C" void lv_isp_start(void);

#define LOG(fmt, ...)       IOLog("LV ISP: " fmt "\n", ##__VA_ARGS__)

static uint32_t s_isp_log = 300;
static volatile SInt32 s_isp_calls;

static unsigned
isp_ms(void)
{
	uint64_t ns;
	absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
	return (unsigned)(ns / 1000000);
}

class AppleH10CamIn : public IOService {
	OSDeclareDefaultStructors(AppleH10CamIn);
public:
	bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
};

OSDefineMetaClassAndStructors(AppleH10CamIn, IOService);

bool
AppleH10CamIn::start(IOService *provider)
{
	if (!IOService::start(provider)) {
		return false;
	}
	setProperty(kIOUserClientClassKey, "AppleH10CamInUserClient");
	registerService();
	return true;
}

class AppleH10CamInUserClient : public IOUserClient {
	OSDeclareDefaultStructors(AppleH10CamInUserClient);

	char fWho[24];

public:
	bool initWithTask(task_t owningTask, void *securityID, UInt32 type, OSDictionary *properties) APPLE_KEXT_OVERRIDE;
	IOReturn clientClose(void) APPLE_KEXT_OVERRIDE;
	IOReturn externalMethod(uint32_t selector, IOExternalMethodArguments *args,
	    IOExternalMethodDispatch *dispatch, OSObject *target, void *reference) APPLE_KEXT_OVERRIDE;
};

OSDefineMetaClassAndStructors(AppleH10CamInUserClient, IOUserClient);

bool
AppleH10CamInUserClient::initWithTask(task_t owningTask, void *securityID, UInt32 type, OSDictionary *properties)
{
	if (!IOUserClient::initWithTask(owningTask, securityID, type, properties)) {
		return false;
	}
	proc_selfname(fWho, sizeof(fWho));
	LOG("t=%u open type %u by %s", isp_ms(), (unsigned)type, fWho);
	return true;
}

IOReturn
AppleH10CamInUserClient::clientClose(void)
{
	LOG("t=%u closed by %s", isp_ms(), fWho);
	terminate();
	return kIOReturnSuccess;
}

IOReturn
AppleH10CamInUserClient::externalMethod(uint32_t selector, IOExternalMethodArguments *args,
    __unused IOExternalMethodDispatch *dispatch, __unused OSObject *target, __unused void *reference)
{
	SInt32 n = OSIncrementAtomic(&s_isp_calls);
	if ((uint32_t)n < s_isp_log) {
		char sc[80] = "", st[72] = "";
		size_t u = 0;
		for (uint32_t i = 0; i < args->scalarInputCount && i < 6 && u < sizeof(sc) - 20; i++) {
			u += (size_t)snprintf(sc + u, sizeof(sc) - u, " %llx", (unsigned long long)args->scalarInput[i]);
		}
		const uint8_t *in = (const uint8_t *)args->structureInput;
		u = 0;
		for (uint32_t i = 0; in != NULL && i < args->structureInputSize && i < 32 && u < sizeof(st) - 3; i++) {
			u += (size_t)snprintf(st + u, sizeof(st) - u, "%02x", in[i]);
		}
		LOG("t=%u #%d sel %u by %s: scalars in %u [%s ] struct in %u%s [%s] out scalars %u struct %u%s%s",
		    isp_ms(), (int)n, selector, fWho, args->scalarInputCount, sc, args->structureInputSize,
		    args->structureInputDescriptor != NULL ? " (descriptor)" : "", st, args->scalarOutputCount,
		    args->structureOutputSize, args->structureOutputDescriptor != NULL ? " (descriptor)" : "",
		    args->asyncWakePort != MACH_PORT_NULL ? " async" : "");
	}
	for (uint32_t i = 0; i < args->scalarOutputCount; i++) {
		args->scalarOutput[i] = 0;
	}
	if (args->structureOutput != NULL && args->structureOutputSize != 0) {
		bzero(args->structureOutput, args->structureOutputSize);
	}
	return kIOReturnSuccess;
}

extern "C" void
lv_isp_start(void)
{
	uint32_t on = 0;
	PE_parse_boot_argn("lv_isp", &on, sizeof(on));
	if (on == 0) {
		return;
	}
	PE_parse_boot_argn("lv_isp_log", &s_isp_log, sizeof(s_isp_log));
	AppleH10CamIn *svc = OSTypeAlloc(AppleH10CamIn);
	IOService *root = IOService::getPlatform();
	if (svc == NULL || root == NULL || !svc->init() || !svc->attach(root) || !svc->start(root)) {
		LOG("AppleH10CamIn did not start");
		OSSafeReleaseNULL(svc);
		return;
	}
	svc->release();
	LOG("t=%u AppleH10CamIn published (lv_isp=%u: every call logged and answered with success)", isp_ms(), on);
}
''')

patch(f'{tree}/iokit/conf/files.arm64', '''iokit/Kernel/arm/LavenderVenus.cpp                               optional iokitcpp
''', '''iokit/Kernel/arm/LavenderVenus.cpp                               optional iokitcpp
iokit/Kernel/arm/LavenderIsp.cpp                                 optional iokitcpp
''')
tm = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
patch(tm, '''			lv_venus_start();                       /* LavenderVenus.cpp (lv_venus=N) */
''', '''			lv_venus_start();                       /* LavenderVenus.cpp (lv_venus=N) */
			lv_isp_start();                         /* LavenderIsp.cpp (lv_isp=1, mk_isp1.py) */
''')
patch(tm, '''extern "C" void lv_venus_start(void);
''', '''extern "C" void lv_venus_start(void);
extern "C" void lv_isp_start(void);
''')
print('mk_isp1: ok')
