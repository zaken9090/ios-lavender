/*
 * Host (x86_64 glibc) self-test for the patched libwrap, PC only.
 * Mimics what the Adreno blob does on KGSL, against libwrap built in FAKE
 * mode (ioctls on /dev/kgsl-3d0 are emulated, nothing reaches a kernel):
 *   GETPROPERTY(DEVICE_INFO) -> GPUOBJ_ALLOC -> GPUOBJ_INFO -> mmap(id<<12)
 *   -> write a5xx PM4 (pkt4 to the UBWC-related registers) -> GPU_COMMAND
 * plus a GPUOBJ_INFO for an unknown id (imported dma-buf case, NULL deref
 * upstream) and a non-kgsl ioctl (FIONREAD on a pipe) that upstream libwrap
 * swallowed (returned the fd number without doing the ioctl).
 * The resulting .rd is decoded with Mesa cffdump by selftest.sh.
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>
#define __user
#include "msm_kgsl.h"

static unsigned parity(unsigned v)
{
	v ^= v >> 16; v ^= v >> 8; v ^= v >> 4; v &= 0xf;
	return (~0x6996 >> v) & 1;
}
static uint32_t pkt4(unsigned reg, unsigned cnt)
{
	return 0x40000000u | cnt | (parity(cnt) << 7) | ((reg & 0x3ffff) << 8) | (parity(reg) << 27);
}

static uint32_t pkt7(unsigned op, unsigned cnt)
{
	return 0x70000000u | cnt | (parity(cnt) << 15) | ((op & 0x7f) << 16) | (parity(op) << 23);
}

int main(void)
{
	int fd = open("/dev/kgsl-3d0", O_RDWR);
	if (fd < 0) { perror("open"); return 1; }

	struct kgsl_devinfo di = {0};
	struct kgsl_device_getproperty gp = { .type = KGSL_PROP_DEVICE_INFO, .value = &di, .sizebytes = sizeof(di) };
	if (ioctl(fd, IOCTL_KGSL_DEVICE_GETPROPERTY, &gp)) { perror("getprop"); return 1; }
	printf("sim: gpu_id=%u chip_id=%08x\n", di.gpu_id, di.chip_id);

	struct kgsl_gpuobj_alloc ga = { .size = 0x1000, .flags = (16 << 8) /* MEMTYPE_COMMAND */ };
	ioctl(fd, IOCTL_KGSL_GPUOBJ_ALLOC, &ga);
	struct kgsl_gpuobj_info gi = { .id = ga.id };
	ioctl(fd, IOCTL_KGSL_GPUOBJ_INFO, &gi);
	uint32_t *cmd = mmap(NULL, 0x1000, PROT_READ | PROT_WRITE, MAP_SHARED, fd, (off_t)ga.id << 12);
	printf("sim: id=%u gpuaddr=%llx host=%p\n", ga.id, (unsigned long long)gi.gpuaddr, cmd);

	/* big "render target" over the cutoff: must not be dumped */
	struct kgsl_gpuobj_alloc rt = { .size = 0x200000, .flags = (2 << 8) /* RENDERBUFFER */ };
	ioctl(fd, IOCTL_KGSL_GPUOBJ_ALLOC, &rt);
	struct kgsl_gpuobj_info ri = { .id = rt.id };
	ioctl(fd, IOCTL_KGSL_GPUOBJ_INFO, &ri);
	void *rtp = mmap(NULL, 0x200000, PROT_READ | PROT_WRITE, MAP_SHARED, fd, (off_t)rt.id << 12);
	(void)rtp;

	/* imported object: no registered buffer -> upstream NULL deref */
	struct kgsl_gpuobj_info imp = { .id = 999 };
	ioctl(fd, IOCTL_KGSL_GPUOBJ_INFO, &imp);

	/* non-kgsl ioctl must really run */
	int p[2]; int n = -1;
	if (pipe(p)) return 1;
	if (write(p[1], "hello", 5) != 5) return 1;
	int r = ioctl(p[0], FIONREAD, &n);
	printf("sim: FIONREAD ret=%d n=%d (%s)\n", r, n, (r == 0 && n == 5) ? "OK" : "BROKEN");

	uint64_t rtaddr = ri.gpuaddr, flag = ri.gpuaddr + 0x100000;
	int i = 0;
	cmd[i++] = pkt4(0xe141, 1);          /* RB_RENDER_CNTL: FLAG_MRTS = 1 */
	cmd[i++] = (1 << 16);
	cmd[i++] = pkt4(0xe152, 1);          /* RB_MRT[0].BUF_INFO */
	cmd[i++] = 0x30 | (2 << 8);          /* fmt 0x30 RGBA8, TILE5_3 */
	cmd[i++] = pkt4(0xe153, 4);          /* RB_MRT[0].PITCH/ARRAY_PITCH/BASE_LO/HI */
	cmd[i++] = 4352; cmd[i++] = 4352 * 2368; cmd[i++] = (uint32_t)rtaddr; cmd[i++] = rtaddr >> 32;
	cmd[i++] = pkt4(0xe243, 4);          /* RB_MRT_FLAG_BUFFER[0] ADDR_LO/HI/PITCH/ARRAY_PITCH */
	cmd[i++] = (uint32_t)flag; cmd[i++] = flag >> 32; cmd[i++] = 0x80 >> 6 << 6; cmd[i++] = 0x10000;
	cmd[i++] = pkt4(0xe213, 1);          /* RB_RESOLVE_CNTL_3 = 0xf (gmem->mem w/ flag) */
	cmd[i++] = 0xf;
	cmd[i++] = pkt4(0xe263, 3);          /* RB_BLIT_FLAG_DST_LO/HI/PITCH */
	cmd[i++] = (uint32_t)flag; cmd[i++] = flag >> 32; cmd[i++] = 0x80;
	cmd[i++] = pkt4(0x0cc6, 1);          /* RB_MODE_CNTL (normally kernel-only) */
	cmd[i++] = 0x44;
	/* CP_LOAD_STATE4 direct, SB4_FS_TEX, ST4_CONSTANTS, 1 unit = 12-dword A5XX_TEX_CONST */
	cmd[i++] = pkt7(0x30, 3 + 12);
	cmd[i++] = (0 << 16) | (4 << 18) | (1 << 22);
	cmd[i++] = 1;
	cmd[i++] = 0;
	cmd[i++] = 0x30 << 22;                         /* TEX_CONST_0: FMT RGBA8 */
	cmd[i++] = 1080 | (2340 << 15);                /* TEX_CONST_1: W/H */
	cmd[i++] = (4352 << 7) | (3 << 0);             /* TEX_CONST_2: PITCH, FETCHSIZE */
	cmd[i++] = (1 << 27) | (1 << 28);              /* TEX_CONST_3: TILE_ALL | FLAG */
	cmd[i++] = (uint32_t)rtaddr; cmd[i++] = rtaddr >> 32;
	cmd[i++] = 0; cmd[i++] = (uint32_t)flag; cmd[i++] = flag >> 32;
	cmd[i++] = 0x40; cmd[i++] = 0; cmd[i++] = 0;

	struct kgsl_command_object co = { .gpuaddr = gi.gpuaddr, .size = i * 4, .flags = KGSL_CMDLIST_IB, .id = ga.id };
	struct kgsl_gpu_command gc = { .cmdlist = (uintptr_t)&co, .cmdsize = sizeof(co), .numcmds = 1, .context_id = 1 };
	ioctl(fd, IOCTL_KGSL_GPU_COMMAND, &gc);
	printf("sim: submitted %d dwords\n", i);
	close(fd);
	return (r == 0 && n == 5) ? 0 : 2;
}
