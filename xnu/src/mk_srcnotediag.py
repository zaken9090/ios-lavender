r"""lavender DIAG: which notifications follow a data source set (selector 8), as a boot-arg.

lv_a2_srcnote (default 3): bit 0 sends 'cval' for control 2, bit 1 the device's 'prop' {'ssrc', 'inpt'}. With 0 the
HAL's own store path (HALS_IOA2Control::SetPropertyData, after the out values match) is the only notifier.

usage: python mk_srcnotediag.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIOAudio2.cpp'
s = open(path, newline='').read()


def rep(old, new, count=1):
    global s
    assert s.count(old) == count, (s.count(old), old[:80])
    s = s.replace(old, new)


rep('''			dev->publish(this);
			dev->notify(2, 0x6376616c /* 'cval' */, first);
			dev->notify(0, 0x70726f70 /* 'prop' */, 0x73737263 /* 'ssrc' */, 0x696e7074 /* 'inpt' */);
			return kIOReturnSuccess;''', '''			dev->publish(this);
			uint32_t note = 3;              /* lavender DIAG (mk_srcnotediag.py) */
			PE_parse_boot_argn("lv_a2_srcnote", &note, sizeof(note));
			LOG("%s: data source notifications %#x", dev->uid, note);
			if (note & 1) {
				dev->notify(2, 0x6376616c /* 'cval' */, first);
			}
			if (note & 2) {
				dev->notify(0, 0x70726f70 /* 'prop' */, 0x73737263 /* 'ssrc' */, 0x696e7074 /* 'inpt' */);
			}
			return kIOReturnSuccess;''')
open(path, 'w', newline='').write(s)
