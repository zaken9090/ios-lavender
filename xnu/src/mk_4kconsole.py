"""lavender: the TOPAZ_4K early console on lavender's splash (patch 1200, PLAN S2: 4 KiB kernel).

Runs k4a-k4c: a TOPAZ_4K kernel printed nothing and the phone reset into MIUI. The base series' 4K paths
still use topaz's splash at 0x5c000000 (patch 1000 moved only the 16K paths to 0x9d400000): the very first
instructions (stage 0, MMU off) store a white band there - no RAM on lavender: reset.

Now, for TOPAZ_4K: stage 0 band, the VA=PA framebuffer blocks, the KVA alias in arm_vm_init and the
console pointer all at 0x9d400000 (2 MB aligned; six 2 MB blocks cover the 10.1 MB of 1080x2340x4).
On topaz the splash had a 1 GB L1 slot of its own; here it shares the slot with the RAM (0x80000000-
0xbfffffff, RAM from 0xaa000000), so the blocks go into the V=P L2 table already there when there is one
(a new L2 table would drop the RAM's mapping); otherwise a new table as before.

usage: python mk_4kconsole.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


st = f'{tree}/osfmk/arm64/start.s'
patch(st, '''#if defined(TOPAZ_4K)
	MOV64	x0, (0x5c000000 + 2368 * 4320)	/* topaz splash framebuffer */
#else''', '''#if defined(TOPAZ_4K)
	MOV64	x0, (0x9d400000 + 2308 * 4320)	/* lavender (mk_4kconsole.py): no RAM at topaz's 0x5c000000 */
#else''')
patch(st, '''	add		x2, x2, PGBYTES
	MOV64	x10, 0x5c000000
	create_l1_table_entry x10, x1, x2, x11, x12, x13
	MOV64	x11, (ARM_TTE_TYPE_BLOCK''', '''	/*
	 * lavender (mk_4kconsole.py): the splash at 0x9d400000 shares its 1 GB L1 slot with the RAM: use the
	 * V=P L2 table already there; only without one make a new table (topaz's way).
	 */
	MOV64	x10, 0x9d400000
	lsr		x12, x10, #(ARM_TT_L1_SHIFT)
	and		x12, x12, #(TTE_PGENTRIES - 1)
	ldr		x13, [x1, x12, lsl #(TTE_SHIFT)]
	and		x12, x13, #(ARM_TTE_VALID | ARM_TTE_TYPE_MASK)
	cmp		x12, #(ARM_TTE_VALID | ARM_TTE_TYPE_TABLE)
	b.ne	Llv_fb_new_table
	and		x16, x13, #(ARM_TTE_TABLE_MASK)	/* the L2 table the blocks go in (x2 stays the allocator) */
	b		Llv_fb_table
Llv_fb_new_table:
	add		x2, x2, PGBYTES
	create_l1_table_entry x10, x1, x2, x11, x12, x13
	mov		x16, x2
Llv_fb_table:
	MOV64	x11, (ARM_TTE_TYPE_BLOCK''')
patch(st, '''	lsr		x12, x12, #(ARM_TT_L2_SHIFT)
	add		x13, x2, x12, lsl #(TTE_SHIFT)
	mov		x12, #6
Ltopaz_fb_block:''', '''	lsr		x12, x12, #(ARM_TT_L2_SHIFT)
	add		x13, x16, x12, lsl #(TTE_SHIFT)
	mov		x12, #6
Ltopaz_fb_block:''')
avi = f'{tree}/osfmk/arm64/arm_vm_init.c'
patch(avi, '''		l2[first + i] = (0x5c000000ULL + i * ARM_TT_L2_SIZE) | ARM_TTE_VALID | ARM_TTE_TYPE_BLOCK |''',
      '''		l2[first + i] = (0x9d400000ULL + i * ARM_TT_L2_SIZE) | ARM_TTE_VALID | ARM_TTE_TYPE_BLOCK |  /* lavender */''')
se = f'{tree}/osfmk/arm64/sweet_early.c'
patch(se, '''static volatile uint32_t *early_fb = (volatile uint32_t *)(uintptr_t)0x5c000000;  /* topaz splash */''',
      '''static volatile uint32_t *early_fb = (volatile uint32_t *)(uintptr_t)0x9d400000;  /* lavender (mk_4kconsole.py) */''')
print('ok')
