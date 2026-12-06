"""lavender: the microphones as iOS's input device "Codec" (patch 1275, AUDIO-PLAN A11; boot-arg lv_codec=0: none).

VirtualAudio builds the "Built-In Microphone" port from the IOAudio2 device with UID "Codec": one 1-channel
input stream (terminal 'micr') plus an input data-source selector (class 'dsrc', scope 'inpt'); it refuses a
codec input without data sources (docs/IOAUDIO2-ABI.md section 3). Data sources: 'imic' the bottom mic (ADC1),
'smic' and 'fmic' the top one (ADC3); mediaserverd picks 'smic' for the speaker route at start.
StartIO asks TopazAudio for the capture (lv_mic_running, mk_mic.py: codec + AFE INT3_MI2S_TX + ASM read on
session 2), every 5 ms period the engine takes 240 frames of the chosen mic (lv_mic_ch, 0 = bottom) out of
TopazAudio's FIFO (lv_mic_pull: zeros until 50 ms are buffered); StopIO powers the path down again.
While IO runs a line a second gives the peak iOS got.

usage: python mk_codecin.py XNU_TREE   (after mk_haptics.py and mk_mic.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/LavenderIOAudio2.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''extern "C" void lv_snd_volume(uint32_t value);                         /* TopazAudio.cpp: 0..100 */''',
    '''extern "C" void lv_snd_volume(uint32_t value);                         /* TopazAudio.cpp: 0..100 */
extern "C" void lv_mic_running(bool on);                                /* TopazAudio.cpp (mk_mic.py) */
extern "C" void lv_mic_pull(int16_t *out, uint32_t n);
extern "C" void lv_mic_select(uint32_t ch);
/* mk_codecin.py: the data sources of "Codec" and the mic each one records (0 bottom, 1 top) */
#define A2_IMIC 0x696d6963u
static const struct { uint32_t id; const char *name; uint32_t ch; } a2_src[] = {
	{ A2_IMIC, "Bottom", 0 }, { 0x736d6963u /* 'smic' */, "Back", 1 }, { 0x666d6963u /* 'fmic' */, "Front", 1 },
};''')

sub('''	bool haptic;                    /* lavender (mk_haptics.py): "Actuator", the stream drives the motor */''',
    '''	bool haptic;                    /* lavender (mk_haptics.py): "Actuator", the stream drives the motor */
	bool mic;                       /* lavender (mk_codecin.py): "Codec", the stream is the microphone */
	uint32_t source;                /* its data source (a2_src) */''')

# the input data source on "Codec"
sub('''		e->setProperty("controls", c);
		c->release();''', '''		if (mic) {
			/* control 2: input data source (mk_codecin.py) */
			OSDictionary *v = OSDictionary::withCapacity(12);
			OSArray *items = OSArray::withCapacity(3);
			OSString *nm = OSString::withCString("Data Source");
			if (v != NULL && items != NULL && nm != NULL) {
				a2num(v, "control ID", 2);
				a2num(v, "class", 0x64737263);              /* 'dsrc' */
				a2num(v, "base class", 0x736c6374);         /* 'slct' */
				a2num(v, "scope", 0x696e7074);              /* 'inpt' */
				a2num(v, "element", 0);
				a2num(v, "value", source != 0 ? source : A2_IMIC);
				v->setObject("read only", kOSBooleanFalse);
				v->setObject("name", nm);
				for (unsigned i = 0; i < sizeof(a2_src) / sizeof(a2_src[0]); i++) {
					OSDictionary *it = OSDictionary::withCapacity(4);
					OSString *inm = OSString::withCString(a2_src[i].name);
					if (it != NULL && inm != NULL) {
						a2num(it, "value", a2_src[i].id);
						it->setObject("name", inm);
						a2num(it, "kind", 0);
						items->setObject(it);
					}
					OSSafeReleaseNULL(it);
					OSSafeReleaseNULL(inm);
				}
				v->setObject("selectors", items);
				c->setObject(v);
			}
			OSSafeReleaseNULL(v);
			OSSafeReleaseNULL(items);
			OSSafeReleaseNULL(nm);
		}
		e->setProperty("controls", c);
		c->release();''')

sub('''		if (!isInput && !haptic) {
			lv_snd_running(true);
		}''', '''		if (!isInput && !haptic) {
			lv_snd_running(true);
		}
		if (mic) {
			lv_mic_running(true);
		}''')
sub('''		if (!isInput && !haptic) {
			lv_snd_running(false);
		}''', '''		if (!isInput && !haptic) {
			lv_snd_running(false);
		}
		if (mic) {
			lv_mic_running(false);
		}''')

# the engine: a mic period into the ring at the hardware position
sub('''			bzero(at, first * 2 * ch);
			if (rest != 0) {
				bzero(buf, rest * 2 * ch);
			}
		}''', '''			bzero(at, first * 2 * ch);
			if (rest != 0) {
				bzero(buf, rest * 2 * ch);
			}
		} else if (mic) {
			lv_mic_pull(at, first);
			if (rest != 0) {
				lv_mic_pull(buf, rest);
			}
			for (uint32_t i = 0; i < first; i++) {
				int32_t v = at[i] < 0 ? -at[i] : at[i];
				peak = v > peak ? v : peak;
			}
		}''')
sub('''		if (!isInput && mach_absolute_time() - lastlog > a2abs(A2Rate)) {''',
    '''		if ((!isInput || mic) && mach_absolute_time() - lastlog > a2abs(A2Rate)) {''')

# SetControlValue on the data source
sub('''		return kIOReturnBadArgument;
	case 3:''', '''		if (a->scalarInputCount >= 2 && a->scalarInput[0] == 2 && dev->mic) {
			for (unsigned i = 0; i < sizeof(a2_src) / sizeof(a2_src[0]); i++) {
				if (a->scalarInput[1] == a2_src[i].id) {
					dev->source = a2_src[i].id;
					lv_mic_select(a2_src[i].ch);
					LOG("%s: data source %s (%s mic)", dev->uid, a2_src[i].name, a2_src[i].ch ? "top" : "bottom");
					if (a->scalarOutputCount >= 1) {
						a->scalarOutput[0] = dev->source;
						a->scalarOutputCount = 1;
					}
					return kIOReturnSuccess;
				}
			}
			LOG("%s: unknown data source %#llx", dev->uid, a->scalarInput[1]);
		}
		return kIOReturnBadArgument;
	case 3:''')

sub('''a2publish(IOService *res, bool input, const char *uid, const char *nubName, bool haptic = false)''',
    '''a2publish(IOService *res, bool input, const char *uid, const char *nubName, bool haptic = false, bool mic = false)''')
sub('''		d->haptic = haptic;     /* (before initRole: the ring's size follows channels()) */''',
    '''		d->haptic = haptic;     /* (before initRole: the ring's size follows channels()) */
		d->mic = mic;''')
sub('''		LOG("published Actuator %d (haptics: PM660 motor)", a);
	}''', '''		LOG("published Actuator %d (haptics: PM660 motor)", a);
	}
	uint32_t codec = 1;
	(void)PE_parse_boot_argn("lv_codec", &codec, sizeof(codec));
	if (res != NULL && codec) {
		bool m = a2publish(res, true, "Codec", "lavender-audio-codec", false, true);
		LOG("published Codec %d (microphone input, data source imic)", m);
	}''')
open(p, 'w', newline='\n').write(s)
print('ok')
