"""lavender: with glpace=1, a line for every long frame of backboardd - where its time went (eagl.c).

App opens show 15-25 frames a run that take 50-150 ms in backboardd itself (pace "long", the GPU wait
small), with "tl: slow glFlush" 15-90 ms and full-screen glTexImage2D up to 150 ms (glslow). A fixed GPU
clock (647 MHz) changed nothing. eagl's glFlush also ends the frame (frame_end: wait, copy-out of the
targets that are copies, by glReadPixels), so this splits a long frame:

  tl: long f N: render R us = gl G + ca C; flush F, wait W, copy-out O (copied K, in place P), attach A,
      uploads U (B KB), draws D, calls L

  render   first GL call to the frame's end (as the pace line)
  gl       time inside eagl's GL entry points this frame; ca = the rest (CoreAnimation's own work)
  flush    inside glFlush itself (Mesa's flush, before frame_end)
  wait     frame_end's wait for the GPU; copy-out: frame_end's readbacks of copied targets
  attach   -attachImage: the start-up sum and copy of IOSurfaces attached this frame
  uploads  textures refilled from IOSurfaces this frame (surface_to_texture)

A frame is long when render > 3 panel periods (glpace_us). Off unless glpace=1.

usage: python patch_longframe.py EAGL_C   (after patch_pace.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''		prev_after = after;
''', '''		prev_after = after;
		{
			/* lavender (patch_longframe.py): where a long frame's time went */
			static uint64_t lf_gl_prev;
			uint64_t gl = e->gl_us - lf_gl_prev;

			lf_gl_prev = e->gl_us;
			if (render > 3 * pace_period) {
				say("tl: long f %u: render %llu us = gl %llu + ca %llu; flush %llu, wait %llu, copy-out %llu (copied %u, "
				    "in place %u), attach %llu, uploads %u (%llu KB), draws %u, calls %u\\n", e->frames, render, gl,
				    render > gl ? render - gl : 0, e->flushing, gpu, after - waited, copied, in_place, e->attaching,
				    e->uploads, e->upload_bytes >> 10, e->draws, e->calls);
			}
		}
''')
open(path, 'w', newline='').write(s)
print('patch_longframe: ok')
