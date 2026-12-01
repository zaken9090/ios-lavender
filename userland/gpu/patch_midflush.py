"""lavender: glmidflush=N - the GPU gets a frame's work every N draws, not only at its end (eagl.c).

In the app switcher CoreAnimation calls glFlush once a frame, at its end (glwho, run bw1): the GPU gets ~13 ms of
CPU-built work in one piece after the CPU is done and needs ~15 ms for it - CPU and GPU one after the other, the
swap ~13 ms after the tick, the frame on the panel two periods later (31 fps) with the GPU half idle. Leaving out
any pass (glablate: the shadows, the cards, the header blurs) gained 12-17 % each while the GPU stayed ~50 % busy:
the time is the two in series, not the GPU's load.

With glmidflush=N, after every N draws of CoreAnimation's since the last flush eagl calls the library's glFlush
(not eagl's: no frame end, no copy out), so Mesa submits what it has and the GPU works while CoreAnimation
builds the rest. 0 (default): off.

usage: python patch_midflush.py EAGL_C   (last of the eagl patches in userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int scan_last = -1;''', '''static int scan_last = -1;
static unsigned midflush_every, midflush_n, midflush_done;     /* lavender: boot-arg glmidflush=N (patch_midflush.py) */''')

for call in ['glDrawElements(mode, count, type, indices);', 'glDrawArrays(mode, first, count);']:
    sub('''		plain = plain_draw_begin(e, enabled);
		''' + call + '''
		if (plain) {
			plain_draw_end(e, enabled);
		}
	}''', '''		plain = plain_draw_begin(e, enabled);
		''' + call + '''
		if (plain) {
			plain_draw_end(e, enabled);
		}
	}
	if (midflush_every != 0 && !memo_skip && ++midflush_n >= midflush_every) {
		midflush_n = 0;
		midflush_done++;
		glFlush();                              /* lavender: patch_midflush.py - the library's, not a frame end */
	}''')

# a frame end (eagl's glFlush / glFinish) starts the count again
sub('''	clear_now(e);
	began = now_us();
	glFlush();
	e->flushing += now_us() - began;''', '''	clear_now(e);
	began = now_us();
	glFlush();
	midflush_n = 0;                         /* lavender: patch_midflush.py */
	e->flushing += now_us() - began;''')

sub('''		zero_on = strstr(arguments, "glzero=0") == NULL;        /* lavender: patch_zero.py */''',
    '''		zero_on = strstr(arguments, "glzero=0") == NULL;        /* lavender: patch_zero.py */
		if ((argument = strstr(arguments, "glmidflush=")) != NULL) {   /* lavender: patch_midflush.py */
			midflush_every = (unsigned)strtoul(argument + 11, NULL, 10);
		}''')

open(path, 'w', newline='\n').write(s)
print('ok')
