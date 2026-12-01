"""lavender: glablate=P[,P...] - draws of these CoreAnimation programs are left out (eagl.c, DIAGNOSTIC only).

To measure what a pass of a scene costs on the GPU (timer queries read 0 ns here): leave its program's draws out
and compare GPU busy / fps (the picture is wrong meanwhile). Program numbers as in a GL trace ("program N").
Up to 8 numbers. Line once: "redwood-gl: ablate: programs ...".

usage: python patch_ablate.py EAGL_C   (last of the eagl patches in userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int scan_last = -1;''', '''static int scan_last = -1;
static GLuint ablate[8];                /* lavender: boot-arg glablate=P,P... (patch_ablate.py, diagnostic) */
static unsigned ablate_n;''')

for call in ['glDrawElements(mode, count, type, indices);', 'glDrawArrays(mode, first, count);']:
    sub('''		plain = plain_draw_begin(e, enabled);
		''' + call, '''		plain = plain_draw_begin(e, enabled);
		for (unsigned i = 0; i < ablate_n; i++) {
			if (e->program == ablate[i]) {
				goto ablated;           /* lavender: patch_ablate.py */
			}
		}
		''' + call)

# the label after the draw, before plain_draw_end, in both draw entries
sub('''		glDrawElements(mode, count, type, indices);
		if (plain) {''', '''		glDrawElements(mode, count, type, indices);
ablated:
		if (plain) {''')
sub('''		glDrawArrays(mode, first, count);
		if (plain) {''', '''		glDrawArrays(mode, first, count);
ablated:
		if (plain) {''')

sub('''		zero_on = strstr(arguments, "glzero=0") == NULL;        /* lavender: patch_zero.py */''',
    '''		zero_on = strstr(arguments, "glzero=0") == NULL;        /* lavender: patch_zero.py */
		if ((argument = strstr(arguments, "glablate=")) != NULL) {     /* lavender: patch_ablate.py */
			char *end = (char *)argument + 9;

			while (ablate_n < 8) {
				unsigned long p = strtoul(end, &end, 10);

				if (p == 0) {
					break;
				}
				ablate[ablate_n++] = (GLuint)p;
				if (*end != ',') {
					break;
				}
				end++;
			}
			say("redwood-gl: ablate: %u programs left out (first %u)''' + NL + '''", ablate_n, ablate_n ? ablate[0] : 0);
		}''')

open(path, 'w', newline='\n').write(s)
print('ok')
