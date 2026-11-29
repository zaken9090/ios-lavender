"""lavender: diagnostic bands in start.s for the TOPAZ_4K bring-up (patch 1201; remove when the 4K kernel boots).

Runs k4a-k4e: a TOPAZ_4K kernel shows nothing past the shim's text and the phone resets into MIUI. The
kernel's own early marks (sweet_early_mark: stage N = a 48-pixel block at x = 48N in the bottom 32 rows,
stage 1 at arm_init) never appear. Two more bands in the same rows, right of those, written VA=PA:
  yellow, x 600-700: right after the exception vectors are set (MMU still off)
  green,  x 720-820: just before start.s returns into arm_init (MMU on, V=P mapping incl. the splash)
The stage-0 white band (x 0-64) is the kernel's first store.

usage: python mk_4kmarks.py XNU_TREE   (after mk_4kconsole.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


BAND = '''#if defined(SWEET) && defined(TOPAZ_4K)
	/* lavender (mk_4kmarks.py): {what} */
	MOV64	x9, (0x9d400000 + 2308 * 4320 + {x0} * 4)
	MOV64	x10, {color}
	mov		x14, #4320
	mov		x11, #32
1:	mov		x12, #100
	mov		x13, x9
2:	str		w10, [x13], #4
	subs	x12, x12, #1
	b.ne	2b
	add		x9, x9, x14
	subs	x11, x11, #1
	b.ne	1b
	dsb		sy
#endif
'''

st = f'{tree}/osfmk/arm64/start.s'
patch(st, '''	// Set low reset vector before attempting any loads
	adrp	x0, EXT(LowExceptionVectorBase)@page
	add		x0, x0, EXT(LowExceptionVectorBase)@pageoff
	MSR_VBAR_EL1_X0
''', '''	// Set low reset vector before attempting any loads
	adrp	x0, EXT(LowExceptionVectorBase)@page
	add		x0, x0, EXT(LowExceptionVectorBase)@pageoff
	MSR_VBAR_EL1_X0
''' + BAND.format(what="yellow: vectors set, MMU off", x0=600, color="0xffffff00"))
patch(st, '''	// Return to arm_init()
	ret

Ltrampoline:''', BAND.format(what="green: MMU on, returning into arm_init", x0=720, color="0xff00ff00") + '''	// Return to arm_init()
	ret

Ltrampoline:''')
print('ok')
