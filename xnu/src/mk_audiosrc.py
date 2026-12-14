r"""lavender: the Codec input data source is a multi-selector, as the HAL uses it (patch 1435).

Every Camera start waited 2 s: the HAL makes sub-ports 'smic' and 'fmic' active together on the Codec device ("Setting
sub-ports active on device 33: { 'smic', 'fmic' }"), i.e. sets two items of the input data source control (control 2,
'dsrc'), then waits for the change ("timed out waiting 2000 milliseconds for property data to be set for property
[ssrc/inpt/0] (property was set = 0)"). The control was published as a single selector: the HAL could not set two
items and never called the driver.

Now control 2 is published with "multi-selector" (docs/IOAUDIO2-ABI.md section 1); its "value" is then an array of
the chosen item IDs (the HAL reads it with CACFDictionary::GetArray, "there is no selector value" otherwise, and fails
the set with 'nope'). The driver takes
SetMultiControlValue (selector 8: in the control ID, then the item IDs; out the applied item IDs): the top microphone records if any chosen item is a
top one ('smic' back, 'fmic' front), else the bottom one. Like a single set (selector 2) it republishes the device
and sends 'cval' for control 2 and the device's 'prop' {'ssrc', 'inpt'}.

Open: the HAL still waits its 2 s for [ssrc/inpt/0] although the set reaches the driver and the out values match
what it asked for (HALS_IOA2Control::SetPropertyData compares them before it updates its cached "value").

usage: python mk_audiosrc.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIOAudio2.cpp'
s = open(path, newline='').read()


def rep(old, new, count=1):
    global s
    assert s.count(old) == count, (s.count(old), old[:80])
    s = s.replace(old, new)


# the control: a multi-selector
rep('''			a2num(v, "class", 0x64737263);              /* 'dsrc' */
				a2num(v, "base class", 0x736c6374);         /* 'slct' */''', '''			a2num(v, "class", 0x64737263);              /* 'dsrc' */
				a2num(v, "base class", 0x736c6374);         /* 'slct' */
				v->setObject("multi-selector", kOSBooleanTrue);     /* lavender (mk_audiosrc.py) */''')

# the chosen items: a mask over a2_src
rep('''	uint32_t source;                /* its data source (a2_src) */''', '''	uint32_t source;                /* its data source (a2_src) */
	uint32_t srcMask;               /* lavender (mk_audiosrc.py): the chosen items, a bit per a2_src entry */''')
rep('''				a2num(v, "value", source != 0 ? source : A2_IMIC);''', '''				OSArray *cur = OSArray::withCapacity(3);  /* (mk_audiosrc.py) multi-selector: the chosen IDs */
				for (unsigned i = 0; cur != NULL && i < sizeof(a2_src) / sizeof(a2_src[0]); i++) {
					bool on = srcMask != 0 ? (srcMask >> i & 1) != 0 : a2_src[i].id == (source != 0 ? source : A2_IMIC);
					OSNumber *num = on ? OSNumber::withNumber(a2_src[i].id, 32) : NULL;
					if (num != NULL) {
						cur->setObject(num);
						num->release();
					}
				}
				if (cur != NULL) {
					v->setObject("value", cur);
					cur->release();
				}''')

# a single set tells the HAL too
rep('''				LOG("%s: data source %s (%s mic)", dev->uid, a2_src[i].name, a2_src[i].ch ? "top" : "bottom");''',
    '''				LOG("%s: data source %s (%s mic)", dev->uid, a2_src[i].name, a2_src[i].ch ? "top" : "bottom");
				dev->srcMask = 1u << i;         /* lavender (mk_audiosrc.py) */
				dev->publish(dev);      /* the registry's control value: a multi-selector is re-read from the device */
				dev->publish(this);
				dev->notify(2, 0x6376616c /* 'cval' */, dev->source);
				dev->notify(0, 0x70726f70 /* 'prop' */, 0x73737263 /* 'ssrc' */, 0x696e7074 /* 'inpt' */);''')

# selector 8: SetMultiControlValue
rep('''	case 5:
	case 6:
	case 12:
		return kIOReturnSuccess;
	default:
		return kIOReturnUnsupported;''', '''	case 8:                                         /* lavender (mk_audiosrc.py): SetMultiControlValue */
		if (dev->mic && a->structureInput != NULL && a->structureInputSize >= 8) {
			uint32_t w[8] = { 0 }, n = a->structureInputSize / 4 > 8 ? 8 : a->structureInputSize / 4;
			memcpy(w, a->structureInput, n * 4);
			LOG("%s: multi control set, %u bytes: %#x %#x %#x %#x %#x %#x", dev->uid, a->structureInputSize, w[0], w[1],
			    w[2], w[3], w[4], w[5]);
			uint32_t first = 0, ch = 0, mask = 0;
			for (uint32_t k = 1; k < n; k++) {
				for (unsigned i = 0; i < sizeof(a2_src) / sizeof(a2_src[0]); i++) {
					if (w[k] == a2_src[i].id) {
						first = first != 0 ? first : w[k];
						ch |= a2_src[i].ch;
						mask |= 1u << i;
					}
				}
			}
			if (w[0] != 2 || first == 0) {
				return kIOReturnBadArgument;
			}
			dev->source = first;
			dev->srcMask = mask;
			lv_mic_select(ch);
			LOG("%s: data sources set (%s mic)", dev->uid, ch ? "top" : "bottom");
			/* out: the applied item IDs (the HAL's out values, compared with what it asked for), no control ID */
			const uint8_t *vals = (const uint8_t *)a->structureInput + 4;
			uint32_t o = a->structureInputSize - 4;
			if (a->structureOutput != NULL) {
				o = a->structureOutputSize < o ? a->structureOutputSize & ~3u : o;
				memcpy(a->structureOutput, vals, o);
				a->structureOutputSize = o;
			} else if (a->structureOutputDescriptor != NULL) {
				o = a->structureOutputDescriptorSize < o ? a->structureOutputDescriptorSize & ~3u : o;
				a->structureOutputDescriptor->writeBytes(0, vals, o);
				a->structureOutputDescriptorSize = o;
			}
			dev->publish(dev);              /* the HAL re-reads a multi-selector's value from the device on 'cval' */
			dev->publish(this);
			dev->notify(2, 0x6376616c /* 'cval' */, first);
			dev->notify(0, 0x70726f70 /* 'prop' */, 0x73737263 /* 'ssrc' */, 0x696e7074 /* 'inpt' */);
			return kIOReturnSuccess;
		}
		return kIOReturnBadArgument;
	case 5:
	case 6:
	case 12:
		return kIOReturnSuccess;
	default:
		return kIOReturnUnsupported;''')
open(path, 'w', newline='').write(s)
