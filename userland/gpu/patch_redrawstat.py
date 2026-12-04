"""lavender: how much of the display CoreAnimation redraws per frame (eagl.c, with gllog=1; diagnostics).

The heavy GPU mode (a backboardd life that passes ~1.4x the pixels per frame, cured by restarting
backboardd) showed, in a trace of the lock screen, frames that start with the scissor off - the whole
screen drawn anew - where the other life drew only the 64x32 box of the status bar's dots. To count it
for every frame, the once-a-second "display frames" line now also gives how many frames began with the
scissor off (whole screen) and the mean area of the box the others began with.

usage: python patch_redrawstat.py EAGL_C   (after patch_ablate.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''		static unsigned frames, busy, freed;
		static uint64_t said;
		uint64_t t0 = now_us();

		frames++;
''', '''		static unsigned frames, busy, freed, whole;
		static uint64_t said, boxed_px;
		uint64_t t0 = now_us();

		frames++;
		if (!glIsEnabled(GL_SCISSOR_TEST)) {
			whole++;                        /* lavender: patch_redrawstat.py - the frame redraws the whole screen */
		} else {
			GLint box[4] = { 0, 0, 0, 0 };

			glGetIntegerv(GL_SCISSOR_BOX, box);
			boxed_px += (uint64_t)(box[2] > 0 ? box[2] : 0) * (uint64_t)(box[3] > 0 ? box[3] : 0);
		}
''')
sub('''				say("redwood-gl: %u display frames, %u began in a surface in use, %u of them let go while waiting\\n", frames, busy, freed);
			}
			said = t0;
			frames = busy = freed = 0;''', '''				say("redwood-gl: %u display frames, %u began in a surface in use, %u of them let go while waiting; "
				    "%u began whole (scissor off), the others in a box of %llu Kpx on average\\n", frames, busy, freed,
				    whole, (unsigned long long)(frames > whole ? boxed_px / (frames - whole) / 1000 : 0));
			}
			said = t0;
			frames = busy = freed = whole = 0;
			boxed_px = 0;''')
open(path, 'w', newline='\n').write(s)
print('ok')
