"""lavender: the backlight service gets the properties CoreBrightness really reads (patch 1263).

With sweetbl=1 the AppleARMBacklight service had only backlight-control, brightness-nits and max-nits;
the UI then stayed black. iOS 16.7 CoreBrightness (DisplayCreateWithID) needs IODisplayParameters =
{brightness = {min, max, value}} or it makes no display at all; with new-backlight-architecture = true it
writes brightness-nits / brightness-nits-cap (16.16 nits) here, takes the panel range from
backlight-calibration-parameters (16.16 numbers; without them the panel is 0..1 nit) and the slider from
backlight-marketing-table (u32 16.16 nits, rising; required with the new architecture).
digital-dimming-min-nits equal to the panel minimum keeps CoreBrightness's digital dimming (a colour
matrix over every frame) off; user-accessible-max-nits = the panel maximum. max-nits is read by nobody.
setProperties takes brightness-nits as 16.16 (as before) and brightness-nits-cap as a cap.

usage: python mk_blprops.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''			bl->setProperty("backlight-control", true);
			bl->setProperty("brightness-nits", (unsigned long long)200, 32);
			bl->setProperty("max-nits", (unsigned long long)SWEET_FB_MAX_NITS, 32);
''', '''			bl->setProperty("backlight-control", true);
			bl->setProperty("brightness-nits", (unsigned long long)(200u << 16), 32);
			sweet_bl_props(bl);
''')
# the property set, ahead of the class's setProperties
sub('''IOReturn
AppleARMBacklight::setProperties(OSObject *properties)
{''', '''/*
 * lavender (xnu/src/mk_blprops.py): what iOS 16.7 CoreBrightness reads from the backlight service
 * (DisplayCreateWithID): numbers and data in 16.16 nits. The panel runs 5..SWEET_FB_MAX_NITS nits.
 */
#define LV_BL_MIN_NITS  5u
#define LV_BL_MID_NITS  140u
static void
sweet_bl_data_u32(IOService *s, const char *key, uint32_t v)
{
	OSData *d = OSData::withBytes(&v, sizeof(v));
	if (d != NULL) {
		s->setProperty(key, d);
		d->release();
	}
}

static void
sweet_bl_props(IOService *bl)
{
	bl->setProperty("new-backlight-architecture", true);
	OSDictionary *params = OSDictionary::withCapacity(1);
	OSDictionary *b = OSDictionary::withCapacity(3);
	if (params != NULL && b != NULL) {
		sweet_set_number(b, "min", 0);
		sweet_set_number(b, "max", (uint64_t)SWEET_FB_MAX_NITS << 16);
		sweet_set_number(b, "value", 200u << 16);
		params->setObject("brightness", b);
		bl->setProperty("IODisplayParameters", params);
	}
	OSSafeReleaseNULL(b);
	OSSafeReleaseNULL(params);
	OSDictionary *cal = OSDictionary::withCapacity(9);
	if (cal != NULL) {
		sweet_set_number(cal, "lMinProduct", LV_BL_MIN_NITS << 16);
		sweet_set_number(cal, "lMidProduct", LV_BL_MID_NITS << 16);
		sweet_set_number(cal, "lMaxProduct", (uint64_t)SWEET_FB_MAX_NITS << 16);
		sweet_set_number(cal, "lMinPanel", LV_BL_MIN_NITS << 16);
		sweet_set_number(cal, "lMidPanel", LV_BL_MID_NITS << 16);
		sweet_set_number(cal, "lMaxPanel", (uint64_t)SWEET_FB_MAX_NITS << 16);
		sweet_set_number(cal, "current-for-max-backlight", 20u << 16);         /* mA: power estimates only */
		sweet_set_number(cal, "current-for-mid-backlight", 6u << 16);
		sweet_set_number(cal, "hardware-max-current-limit", 25u << 16);
		bl->setProperty("backlight-calibration-parameters", cal);
		cal->release();
	}
	/* the slider, 17 points evenly over 0..1: nits = min + (max - min) * x^2.2 */
	static const uint16_t curve[17] = {     /* x^2.2 in 1/10000 */
		0, 22, 103, 252, 474, 774, 1156, 1622, 2176, 2820, 3556, 4385, 5310, 6333, 7454, 8676, 10000
	};
	uint32_t table[17];
	for (unsigned i = 0; i < 17; i++) {
		uint64_t n = ((uint64_t)LV_BL_MIN_NITS << 16) +
		    (((uint64_t)(SWEET_FB_MAX_NITS - LV_BL_MIN_NITS) << 16) * curve[i]) / 10000;
		table[i] = (uint32_t)n;
	}
	OSData *t = OSData::withBytes(table, sizeof(table));
	if (t != NULL) {
		bl->setProperty("backlight-marketing-table", t);
		t->release();
	}
	sweet_bl_data_u32(bl, "digital-dimming-min-nits", LV_BL_MIN_NITS << 16);       /* = panel min: no digital dimming */
	sweet_bl_data_u32(bl, "user-accessible-max-nits", (uint32_t)SWEET_FB_MAX_NITS << 16);
}

IOReturn
AppleARMBacklight::setProperties(OSObject *properties)
{''')
sub('''		setProperty("brightness-nits", n);
	}
	return kIOReturnSuccess;''', '''		setProperty("brightness-nits", n);
	}
	OSNumber *cap = d ? OSDynamicCast(OSNumber, d->getObject("brightness-nits-cap")) : NULL;
	if (cap != NULL) {
		setProperty("brightness-nits-cap", cap);        /* (lavender, mk_blprops.py: kept, the panel's own cap is lower) */
	}
	return kIOReturnSuccess;''')
sub('''OSDefineMetaClassAndStructors(AppleARMBacklight, IOService);
''', '''OSDefineMetaClassAndStructors(AppleARMBacklight, IOService);
static void sweet_bl_props(IOService *bl);     /* lavender: mk_blprops.py */
''')
open(path, 'w', newline='\n').write(s)
print('ok')
