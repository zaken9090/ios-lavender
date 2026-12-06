"""lavender: "Codec" as a duplex device - the Receiver / wired-headphones outputs iOS looks for (patch 1278, AUDIO-PLAN A11).

VirtualAudio (Device_Codec_Aspen.cpp) builds the ports of the codec device from HAL properties of "Codec":
- Receiver port: kAudioDevicePropertyMute ('mute', output scope) exists for element 3 (element 4 = a codec speaker,
  5 = Hearing Aid Compliance);
- wired headphones port: kAudioDevicePropertyJackIsConnected ('jack', output scope) exists; a wired mic port the
  same on the input scope.
Both need an output stream on the device. lv_codec_out=1 (default 0 while this is tried) adds to "Codec": an
output stream (ID 2, 2 ch s16 48 kHz, terminal 'rspk'), controls 1 / 5 / 6 / 7 output volume on elements 0..3 (-64..+6 dB in 0.5 dB steps; stored, not applied), control 3
a mute ('mute' / 'togl', output, element 3, "Receiver", starts muted), control 4 the jack ('jack' / 'togl', output,
read only; lv_jack_fake=1 says a plug is in). The output ring is read in the engine's period (the mic's) and only
measured: the per-second line adds the output peak and the receiver mute. Logged: SetControlValue on 3 / 1.

usage: python mk_codecout.py XNU_TREE   (after mk_codecin.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/LavenderIOAudio2.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


# a stream list with a chosen stream ID
sub('''a2streams(uint32_t ch, uint32_t terminal)
{''', '''a2streams(uint32_t ch, uint32_t terminal, uint32_t sid = A2Stream)
{''')
sub('''		a2num(st, "stream ID", A2Stream);''', '''		a2num(st, "stream ID", sid);''')

sub('''	uint32_t source;                /* its data source (a2_src) */''',
    '''	uint32_t source;                /* its data source (a2_src) */
	bool duplex;                    /* lavender (mk_codecout.py): "Codec" also has an output stream (Receiver / headphones) */
	IOBufferMemoryDescriptor *oring;
	uint32_t rcvMute;
	uint32_t ovol[4];               /* output volume per element 0..3 (0..140 = -64 .. +6 dB) */''')

sub('''	if (lock == NULL || statusMem == NULL || ring == NULL) {
		return false;
	}''', '''	rcvMute = 1;
	for (unsigned i = 0; i < 4; i++) {
		ovol[i] = 128;                  /* 0 dB */
	}
	if (duplex) {
		oring = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task, o, A2Ring * 2 * 2, page_size);
		if (oring == NULL) {
			return false;
		}
		bzero(oring->getBytesNoCopy(), oring->getLength());
	}
	if (lock == NULL || statusMem == NULL || ring == NULL) {
		return false;
	}''')

sub('''		e->setProperty(isInput ? "input streams" : "output streams", a);
		a->release();
	}''', '''		e->setProperty(isInput ? "input streams" : "output streams", a);
		a->release();
	}
	if (duplex) {
		OSArray *o = a2streams(2, 0x7273706b /* 'rspk' */, A2Stream + 1);
		if (o != NULL) {
			e->setProperty("output streams", o);
			o->release();
		}
	}''')

# controls 3 (Receiver mute) and 4 (jack)
sub('''		e->setProperty("controls", c);
		c->release();''', '''		if (duplex) {
			/* mk_codecout.py: control 3 the Receiver's mute (element 3), control 4 the headphone jack */
			static const struct { uint32_t id, cls, elem; const char *name; bool ro; } bc[] = {
				{ 3, 0x6d757465 /* 'mute' */, 3, "Receiver", false },
				{ 4, 0x6a61636b /* 'jack' */, 0, "Headphones Jack", true },
			};
			for (unsigned i = 0; i < 2; i++) {
				OSDictionary *v = OSDictionary::withCapacity(10);
				OSString *nm = OSString::withCString(bc[i].name);
				if (v != NULL && nm != NULL) {
					a2num(v, "control ID", bc[i].id);
					a2num(v, "class", bc[i].cls);
					a2num(v, "base class", 0x746f676c);         /* 'togl' */
					a2num(v, "scope", 0x6f757470);              /* 'outp' */
					a2num(v, "element", bc[i].elem);
					a2num(v, "value", bc[i].id == 3 ? rcvMute : a2_jack);
					v->setObject("read only", bc[i].ro ? kOSBooleanTrue : kOSBooleanFalse);
					v->setObject("name", nm);
					c->setObject(v);
				}
				OSSafeReleaseNULL(v);
				OSSafeReleaseNULL(nm);
			}
			/* output volume on elements 0..3 (control IDs 1, 5, 6, 7): VirtualAudio asks 'vdb#' of the port's element;
			 * dB values are 32.32 (the HAL reads them as long long: high word integer, low word fraction) */
			static const uint32_t vid[4] = { 1, 5, 6, 7 };
			for (unsigned el = 0; el < 4; el++) {
				OSDictionary *v = OSDictionary::withCapacity(16), *m = OSDictionary::withCapacity(4);
				OSArray *map = OSArray::withCapacity(1);
				OSString *nm = OSString::withCString(el == 3 ? "Receiver Volume" : "Headphones Volume");
				if (v != NULL && m != NULL && map != NULL && nm != NULL) {
					a2num(v, "control ID", vid[el]);
					a2num(v, "class", 0x766c6d65);              /* 'vlme' */
					a2num(v, "base class", 0x6c65766c);         /* 'levl' */
					a2num(v, "scope", 0x6f757470);              /* 'outp' */
					a2num(v, "element", el);
					a2num(v, "value", ovol[el]);
					v->setObject("read only", kOSBooleanFalse);
					v->setObject("name", nm);
					a2num(v, "minimum value", 0);
					a2num(v, "maximum value", 140);
					a2num(m, "start int value", 0);
					a2num(m, "integer steps", 140);
					a2num(m, "start db value", (uint64_t)(-(int64_t)64 << 32), 64);
					a2num(m, "db per step", (uint64_t)1 << 31, 64);    /* 0.5 dB */
					map->setObject(m);
					v->setObject("range map", map);
					c->setObject(v);
				}
				OSSafeReleaseNULL(v);
				OSSafeReleaseNULL(m);
				OSSafeReleaseNULL(map);
				OSSafeReleaseNULL(nm);
			}
		}
		e->setProperty("controls", c);
		c->release();''')

# the engine: measure the output ring at the same position (nothing plays yet)
sub('''			for (uint32_t i = 0; i < first; i++) {
				int32_t v = at[i] < 0 ? -at[i] : at[i];
				peak = v > peak ? v : peak;
			}
		}''', '''			for (uint32_t i = 0; i < first; i++) {
				int32_t v = at[i] < 0 ? -at[i] : at[i];
				peak = v > peak ? v : peak;
			}
			if (duplex) {
				int16_t *ob = (int16_t *)oring->getBytesNoCopy(), *oat = ob + head * 2;
				for (uint32_t i = 0; i < first * 2; i++) {
					int32_t v = oat[i] < 0 ? -oat[i] : oat[i];
					opeak = v > opeak ? v : opeak;
				}
				bzero(oat, first * 4);
				if (rest != 0) {
					for (uint32_t i = 0; i < rest * 2; i++) {
						int32_t v = ob[i] < 0 ? -ob[i] : ob[i];
						opeak = v > opeak ? v : opeak;
					}
					bzero(ob, rest * 4);
				}
			}
		}''')
sub('''	int32_t peak = 0;
	uint64_t loud_at = 0;''', '''	int32_t peak = 0, opeak = 0;
	uint64_t loud_at = 0;''')
sub('''			LOG("%s: peak %d in the last second, %llu frames, %llu late periods, HAL write end %llu%s", uid, peak, done, late,
			    status()->writeEnd, haptic ? (hap_playing ? ", motor on" : ", motor off") : "");
			peak = 0;''', '''			LOG("%s: peak %d in the last second, %llu frames, %llu late periods, HAL write end %llu%s", uid, peak, done, late,
			    status()->writeEnd, haptic ? (hap_playing ? ", motor on" : ", motor off") : "");
			if (duplex) {
				LOG("%s: output peak %d (receiver %s)", uid, opeak, rcvMute ? "muted" : "on");
			}
			peak = 0;
			opeak = 0;''')

# SetControlValue: control 1 on Codec is stored only; control 3 the Receiver mute
sub('''		if (a->scalarInputCount >= 2 && a->scalarInput[0] == 1 && !dev->isInput) {
			uint32_t v = a->scalarInput[1] > 100 ? 100 : (uint32_t)a->scalarInput[1];
			dev->volume = v;
			lv_snd_volume(v);''', '''		if (a->scalarInputCount >= 2 && a->scalarInput[0] == 3 && dev->duplex) {
			dev->rcvMute = a->scalarInput[1] != 0;
			LOG("%s: Receiver mute %u", dev->uid, dev->rcvMute);
			if (a->scalarOutputCount >= 1) {
				a->scalarOutput[0] = dev->rcvMute;
				a->scalarOutputCount = 1;
			}
			return kIOReturnSuccess;
		}
		if (a->scalarInputCount >= 2 && dev->duplex && (a->scalarInput[0] == 1 || (a->scalarInput[0] >= 5 && a->scalarInput[0] <= 7))) {
			uint32_t el = a->scalarInput[0] == 1 ? 0 : (uint32_t)a->scalarInput[0] - 4;
			uint32_t v = a->scalarInput[1] > 140 ? 140 : (uint32_t)a->scalarInput[1];
			dev->ovol[el] = v;
			LOG("%s: output volume element %u set to %u (%d.%d dB)", dev->uid, el, v, ((int)v - 128) / 2, (v & 1) ? 5 : 0);
			if (a->scalarOutputCount >= 1) {
				a->scalarOutput[0] = v;
				a->scalarOutputCount = 1;
			}
			return kIOReturnSuccess;
		}
		if (a->scalarInputCount >= 2 && a->scalarInput[0] == 1 && !dev->isInput) {
			uint32_t v = a->scalarInput[1] > 100 ? 100 : (uint32_t)a->scalarInput[1];
			dev->volume = v;
			lv_snd_volume(v);''')

sub('''	    type == A2StreamMem + A2Stream ? (IOMemoryDescriptor *)dev->ring : NULL;''',
    '''	    type == A2StreamMem + A2Stream ? (IOMemoryDescriptor *)dev->ring :
	    type == A2StreamMem + A2Stream + 1 && dev->duplex ? (IOMemoryDescriptor *)dev->oring : NULL;''')

sub('''a2publish(IOService *res, bool input, const char *uid, const char *nubName, bool haptic = false, bool mic = false)''',
    '''a2publish(IOService *res, bool input, const char *uid, const char *nubName, bool haptic = false, bool mic = false,
    bool duplex = false)''')
sub('''		d->mic = mic;''', '''		d->mic = mic;
		d->duplex = duplex;''')
sub('''		bool m = a2publish(res, true, "Codec", "lavender-audio-codec", false, true);
		LOG("published Codec %d (microphone input, data source imic)", m);''', '''		uint32_t out = 0;
		(void)PE_parse_boot_argn("lv_codec_out", &out, sizeof(out));
		(void)PE_parse_boot_argn("lv_jack_fake", &a2_jack, sizeof(a2_jack));
		bool m = a2publish(res, true, "Codec", "lavender-audio-codec", false, true, out != 0);
		LOG("published Codec %d (microphone input, data source imic%s)", m,
		    out ? (a2_jack ? "; output: Receiver, jack in (fake)" : "; output: Receiver, jack out") : "");''')

# the jack state the control reports (mk_codecout.py; lv_jack_fake for now)
sub('''#define A2_IMIC 0x696d6963u''', '''#define A2_IMIC 0x696d6963u
static uint32_t a2_jack;                /* mk_codecout.py: headphone jack control value */''')
open(p, 'w', newline='\n').write(s)
print('ok')
