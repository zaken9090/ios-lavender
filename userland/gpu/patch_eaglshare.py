#!/usr/bin/env python3
"""lavender: -[EAGLContext sharegroup], -debugLabel and -setDebugLabel: of our own.

Our -initWithAPI:properties: never runs iOS's own, so the EAGLContext's private part stays NULL and iOS's
-sharegroup reads through it (far 0x8). CoreImage (in mediaserverd, on softpipe: patch_glsoft.py) asks a
context for its sharegroup in wrapEAGLContextCreate and names it with -setDebugLabel:. Ours: no sharegroup
(nil: CoreImage then makes its context without one), the label is ignored.

usage: patch_eaglshare.py work/gpu/eagl.c
"""
import sys

path = sys.argv[1]
s = open(path).read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static unsigned long
my_setParameter(id self, SEL selector, unsigned parameter, const int32_t *values)''', '''/* lavender (patch_eaglshare.py): iOS's own read the private part, which our contexts do not have */
static id
my_sharegroup(id self, SEL selector)
{
	(void)self;
	(void)selector;
	return nil;
}

static id
my_debugLabel(id self, SEL selector)
{
	(void)self;
	(void)selector;
	return nil;
}

static void
my_setDebugLabel(id self, SEL selector, id label)
{
	(void)self;
	(void)selector;
	(void)label;
}

static unsigned long
my_setParameter(id self, SEL selector, unsigned parameter, const int32_t *values)''')

sub('''		{ "dealloc", (IMP)my_dealloc },''', '''		{ "dealloc", (IMP)my_dealloc },
		{ "sharegroup", (IMP)my_sharegroup },          /* lavender: patch_eaglshare.py */
		{ "debugLabel", (IMP)my_debugLabel },
		{ "setDebugLabel:", (IMP)my_setDebugLabel },''')
open(path, 'w').write(s)
print('patch_eaglshare: ok')
