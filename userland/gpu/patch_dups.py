"""lavender: how many of CoreAnimation's state calls repeat the state already set (eagl.c, glpace=1, S5).

CoreAnimation's display thread loses the frames while Settings scrolls (pg4: QuartzCore 39 %, Mesa's GL
front end 26 %, eagl 12 %). Mesa revalidates state (_mesa_update_state, st_update_*) after state calls;
if CoreAnimation sets what is set already, eagl could drop those calls before Mesa. First, count: with
glpace=1, next to the pace line, a line a second

  redwood-gl: dups: program C/D, unit C/D, bind C/D, matrix C/D, attrib C/D

C = calls into eagl's own entries, D = of them the same as the state already set (glUseProgram: the same
program; glActiveTexture: the same unit; glBindTexture 2D: the texture already on that unit;
glUniformMatrix4fv: the same 16 floats for the same program and location as the last time; glVertexAttribPointer:
the same pointer, stride, size and type for that index). Nothing is filtered yet.

usage: python patch_dups.py EAGL_C   (after patch_imageindex.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int pace_lines;                  /* lavender: boot-arg glpace=1 - a pace line a second (patch_pace.py) */
''', '''static int pace_lines;                  /* lavender: boot-arg glpace=1 - a pace line a second (patch_pace.py) */
static unsigned dup_calls[5], dup_same[5];  /* lavender: program, unit, bind, matrix, attrib (patch_dups.py) */
''')
sub('''				    startf, bothf, render_sum / n, render_max, gpu_max, start_max);
			}
''', '''				    startf, bothf, render_sum / n, render_max, gpu_max, start_max);
				say("redwood-gl: dups: program %u/%u, unit %u/%u, bind %u/%u, matrix %u/%u, attrib %u/%u\\n",
				    dup_calls[0], dup_same[0], dup_calls[1], dup_same[1], dup_calls[2], dup_same[2],
				    dup_calls[3], dup_same[3], dup_calls[4], dup_same[4]);      /* patch_dups.py */
			}
			memset(dup_calls, 0, sizeof(dup_calls));
			memset(dup_same, 0, sizeof(dup_same));
''')
sub('''	e->program = program;
	glUseProgram(program);
''', '''	dup_calls[0]++;
	dup_same[0] += program == e->program;   /* lavender: patch_dups.py */
	e->program = program;
	glUseProgram(program);
''')
sub('''	e->unit = unit - 0x84c0;
	glActiveTexture(unit);
''', '''	dup_calls[1]++;
	dup_same[1] += unit - 0x84c0 == e->unit;        /* lavender: patch_dups.py */
	e->unit = unit - 0x84c0;
	glActiveTexture(unit);
''')
sub('''		eagl_trace("glBindTexture(%#x, %u)\\n", target, texture);
	}
	glBindTexture(target, texture);
''', '''		eagl_trace("glBindTexture(%#x, %u)\\n", target, texture);
	}
	dup_calls[2]++;
	dup_same[2] += target == GL_TEXTURE_2D && e->unit < 8 && e->bound[e->unit] == texture;    /* lavender: patch_dups.py */
	glBindTexture(target, texture);
''')
sub('''	e->matrix = value;
	glUniformMatrix4fv(location, count, transpose, value);
''', '''	dup_calls[3]++;
	if (count == 1 && value != NULL) {
		/* lavender (patch_dups.py): the last 16 floats of each (program, location), 64 slots */
		static struct { GLuint program; GLint location; GLfloat v[16]; } last[64];
		unsigned slot = ((unsigned)e->program * 31u + (unsigned)location) & 63;

		if (last[slot].program == e->program && last[slot].location == location &&
		    memcmp(last[slot].v, value, sizeof(last[slot].v)) == 0) {
			dup_same[3]++;
		}
		last[slot].program = e->program;
		last[slot].location = location;
		memcpy(last[slot].v, value, sizeof(last[slot].v));
	}
	e->matrix = value;
	glUniformMatrix4fv(location, count, transpose, value);
''')
sub('''	if (index < 8) {
		e->arrays[index].pointer = pointer;''', '''	dup_calls[4]++;
	dup_same[4] += index < 8 && e->arrays[index].pointer == pointer && e->arrays[index].stride == stride &&
	    e->arrays[index].size == size && e->arrays[index].type == type;      /* lavender: patch_dups.py */
	if (index < 8) {
		e->arrays[index].pointer = pointer;''')
open(path, 'w', newline='\n').write(s)
print('ok')
