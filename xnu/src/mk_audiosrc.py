r"""lavender: a data source change tells the HAL (patch 1435).

Every Camera start waited 2 s: the HAL sets the Codec device's input data source (control 2, 'dsrc') and then waits
for the change to come back ("timed out waiting 2000 milliseconds for property data to be set for property
[ssrc/inpt/0]"). The driver switched the microphone but sent nothing. Like a jack change (control 4), it now sends
'cval' for control 2 with the new value (docs/IOAUDIO2-ABI.md section 4) and republishes the device, so a HAL that
re-reads the registry sees the same value.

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


rep('''				LOG("%s: data source %s (%s mic)", dev->uid, a2_src[i].name, a2_src[i].ch ? "top" : "bottom");''',
    '''				LOG("%s: data source %s (%s mic)", dev->uid, a2_src[i].name, a2_src[i].ch ? "top" : "bottom");
				dev->publish(this);     /* lavender (mk_audiosrc.py): the registry's control value */
				dev->notify(2, 0x6376616c /* 'cval' */, dev->source);   /* the HAL waits for it */''')
open(path, 'w', newline='').write(s)
