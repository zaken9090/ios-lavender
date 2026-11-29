"""lavender: the GPU pool and the modem pool follow where iOS's RAM starts (patch 1189, RAM).

The GPU pool (TopazAdreno, 0xa1000000, 64 MB chunks) was a fixed 1 GB with the modem pool's 16 MB fixed
right after it (TopazModem 0xe1000000), and the ADT's dram-base (tools/mkadt.py) had to match by hand -
an overlap hung the phone (run ra1). The pool's peak in use (xnu 1188) was 326 MB in the bench, so it can
shrink and iOS can have the rest.

Now only the ADT says it: the modem pool is the 16 MB right under the kernel's RAM (gPhysBase), the GPU
pool all from 0xa1000000 up to it (at most 1 GB, whole 64 MB chunks). Boot-arg lv_gpu_pool_mb=N caps it
lower (tests). An ADT with RAM above 0xe2000000 (the old 0x100000000 one) keeps the old layout
(1 GB + modem pool at 0xe1000000: the modem pool must stay below 0xf0000000). Logged once:
"LVGPU pool N MB at 0xa1000000 (RAM from X)".

usage: python mk_gpupoolsize.py XNU_TREE   (after mk_gpupoolstat.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


adr = f'{tree}/iokit/Kernel/arm/TopazAdreno.cpp'
patch(adr, '''#define GPU_POOL_SIZE       0x40000000ull       /* 1 GB */
#define GPU_POOL_UNIT       0x10000ull          /* 64 KB */
#define GPU_POOL_CHUNK      0x4000000ull        /* 64 MB: mapped on first use (1 GB at once is more IO space than there is) */
#define GPU_POOL_CHUNKS     (GPU_POOL_SIZE / GPU_POOL_CHUNK)
''', '''#define GPU_POOL_MAX        0x40000000ull       /* 1 GB at most */
#define GPU_POOL_UNIT       0x10000ull          /* 64 KB */
#define GPU_POOL_CHUNK      0x4000000ull        /* 64 MB: mapped on first use (1 GB at once is more IO space than there is) */
#define GPU_POOL_CHUNKS     (GPU_POOL_MAX / GPU_POOL_CHUNK)
#define GPU_POOL_SIZE       gpu_pool_size()

/*
 * lavender (mk_gpupoolsize.py): the pool reaches up to the modem pool, the 16 MB right under the
 * kernel's RAM (the ADT's dram-base): the ADT alone sets the layout. lv_gpu_pool_mb=N caps it.
 */
extern "C" unsigned long gPhysBase;             /* osfmk/arm64/arm_vm_init.c */
static uint64_t
gpu_pool_size(void)
{
	static uint64_t size;
	if (size == 0) {
		uint64_t top = gPhysBase <= 0xE2000000ul ? (uint64_t)gPhysBase - 0x01000000ull : 0xE1000000ull;
		uint64_t s = top > GPU_POOL_BASE ? top - GPU_POOL_BASE : 0;
		uint32_t mb = 0;
		if (PE_parse_boot_argn("lv_gpu_pool_mb", &mb, sizeof(mb)) && mb != 0 && ((uint64_t)mb << 20) < s) {
			s = (uint64_t)mb << 20;
		}
		if (s > GPU_POOL_MAX) {
			s = GPU_POOL_MAX;
		}
		s &= ~(GPU_POOL_CHUNK - 1);
		if (s == 0) {
			s = GPU_POOL_CHUNK;
		}
		size = s;
		IOLog("LVGPU pool %llu MB at %#llx (RAM from %#lx)\\n", s >> 20, GPU_POOL_BASE, gPhysBase);
	}
	return size;
}
''')
patch(adr, '''	for (unsigned c = 0; c < GPU_POOL_CHUNKS; c++) {
		n += gpu_chunk_va[c] != NULL;''', '''	for (unsigned c = 0; c < GPU_POOL_SIZE / GPU_POOL_CHUNK; c++) {
		n += gpu_chunk_va[c] != NULL;''')
patch(adr, '''		for (uint64_t c = 0; c < GPU_POOL_CHUNKS; c++) {
			range_free(''', '''		for (uint64_t c = 0; c < GPU_POOL_SIZE / GPU_POOL_CHUNK; c++) {
			range_free(''')

mdm = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
patch(mdm, '''#define MODEM_POOL_BASE     0xE1000000ull       /* lavender: right after the GPU pool (0xA1000000 + 1 GB) */
#define MODEM_POOL_SIZE     0x01000000ull       /* 16 MB: metadata, SCM args, rmtfs, CE rings, WMI memory */
''', '''#define MODEM_POOL_SIZE     0x01000000ull       /* 16 MB: metadata, SCM args, rmtfs, CE rings, WMI memory */
/* lavender (mk_gpupoolsize.py): right under the kernel's RAM, above the GPU pool; old ADT (RAM higher): 0xe1000000 */
extern "C" unsigned long gPhysBase;
#define MODEM_POOL_BASE     (gPhysBase <= 0xE2000000ul ? (uint64_t)gPhysBase - MODEM_POOL_SIZE : 0xE1000000ull)
''')
print('ok')
