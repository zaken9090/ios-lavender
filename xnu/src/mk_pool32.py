"""lavender: the GPU pool in chunks of 32 MB, so that it can be 288 MB.

With the camera's own buffers (raw frames, the hardware ISP's, the CPP's) and iOS's surfaces the 256 MB were full: after an
HDR photo and a burst the Video preview got no room for its pictures and dropped every third frame. The ADT's dram-base moves
up by 32 MB (tools/mkadt.py: 0xB4000000); the pool takes whole chunks, and the 16 MB that are left below iOS's RAM stay the
12 megapixel frame's (mk_shot12.py). With the older ADT the pool is 256 MB as before.

usage: python mk_pool32.py XNU_TREE (after mk_shot12.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/iokit/Kernel/arm/TopazAdreno.cpp', '#define GPU_POOL_CHUNK      0x4000000ull        /* 64 MB:',
      '#define GPU_POOL_CHUNK      0x2000000ull        /* 32 MB (mk_pool32.py):')
patch(f'{tree}/bsd/dev/sweet_cam.c', "iOS's RAM starts here; the GPU pool below it has whole 64 MB chunks",
      "iOS's RAM starts here; the GPU pool below it has whole 32 MB chunks")
patch(f'{tree}/bsd/dev/sweet_cam.c', '((base - pool) & ((64u << 20) - 1)) < SH_BUF', '((base - pool) & ((32u << 20) - 1)) < SH_BUF')
print("ok")
