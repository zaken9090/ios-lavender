"""lavender: a shorter pause of the preview and of a Live Photo's clip around a 12 megapixel photo.

The sensor changes its mode for the photo and back, and meanwhile there are no frames: 656 ms. Most of the way there was
waiting twice: first 70 ms for the hardware ISP to end its frame, then the sensor was stopped and its last frame waited for.
Now the sensor stops first; once its last frame is through, the ISP has nothing left and goes off at once. (The sensor's
register tables are 4 times faster since mk_cammod.py.)

usage: python mk_shotfast.py XNU_TREE (after mk_hotpix.py)
"""
import sys

p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''	wr(cr_vfe, 0x478, 0);                           /* CAMIF off at the frame boundary */
	delay(70000);
''', '''	wr(cr_vfe, 0x478, 0);                           /* CAMIF off at the frame boundary */
	delay(vf_empty ? 2000 : 70000);                 /* (mk_shotfast.py) the sensor is off already */
''')
sub('''static void
vf_stop(void)
{
''', '''static bool vf_empty;                   /* lavender (mk_shotfast.py): no frame is in the path */

static void
vf_stop(void)
{
''')
sub('''	vf_stop();
	vf_want_w = 0;                          /* starts again when LavenderIsp asks */
	vf_gen = ~vf_want_gen;
	bad += cam_write_table(&cam_stop, "stop");
	cam_quiet(60);
''', '''	bad += cam_write_table(&cam_stop, "stop");      /* (mk_shotfast.py) the sensor first */
	cam_quiet(60);
	vf_empty = true;
	vf_stop();
	vf_empty = false;
	vf_want_w = 0;                          /* starts again when LavenderIsp asks */
	vf_gen = ~vf_want_gen;
''')
open(p, 'w', newline='\n').write(s)
print("ok")
