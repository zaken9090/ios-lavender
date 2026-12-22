"""lavender: a camera switch asked for just before the standby is not slept through (patch 1590).

1581 lets the other camera go on in the running power session: its start leaves a request (cam_sw), sets the
standby's abort flag and returns. But the standby began by clearing that flag. When the request came after the live
loop had left its streaming part and before it entered the standby (iOS stops one camera and starts the other
~60 ms apart; stopping the stream takes about as long), the abort was wiped out and the session slept its whole
standby, up to 4 s. iOS gave up after 2 s without a frame, closed and opened the camera and asked again; that second
request met the session mid-way and the new camera then streamed nothing ("frames written 0"): a black preview in
every mode until the camera was switched again. Seen in 3 of 6 runs of Time-lapse -> front camera.

Now the standby is not entered, and is left, when the other camera is asked for.

usage: python mk_hotlinger.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/sweet_cam.c'
s = open(path, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	cam_linger_abort = 0;
	OSMemoryBarrier();
	cam_lingering = 1;
	OSMemoryBarrier();
	for (uint32_t t = 0; t < ms && cam_lingering == 1 && !cam_linger_abort; t += 5) {
		IOSleep(5);
	}
''', '''	/*
	 * lavender (mk_hotlinger.py): the other camera asked for already (cam_sw; its abort came before this standby
	 * began and would be cleared here): no standby
	 */
	if (cam_sw != 0 && cam_sw != 0x10) {
		return false;
	}
	cam_linger_abort = 0;
	OSMemoryBarrier();
	cam_lingering = 1;
	OSMemoryBarrier();
	for (uint32_t t = 0; t < ms && cam_lingering == 1 && !cam_linger_abort && (cam_sw == 0 || cam_sw == 0x10); t += 5) {
		IOSleep(5);
	}
''')
open(path, 'w', newline='\n').write(s)
print('ok')
