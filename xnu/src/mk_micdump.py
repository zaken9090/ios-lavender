"""lavender DIAG: the samples iOS's microphone stream gets, to the host (patch 1468 DIAG).

lv_mic_dump=1: from the first input IO start on, micPull's output (the frames iOS reads, all channels, the device
rate) goes into 4 physically contiguous 1 MB chunks until full. lv:micdump K sends chunk K like lv:camraw's frame
(tools/steps.py "blob"); its log line gives the rate and channel count.

usage: python mk_micdump.py XNU_TREE
"""
import sys

t = sys.argv[1]
p = f'{t}/iokit/Kernel/arm/LavenderIOAudio2.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	void micPull(int16_t *dst, uint32_t m);''', '''	void micPull(int16_t *dst, uint32_t m);
	void micPull0(int16_t *dst, uint32_t m);        /* (mk_micdump.py) */''')
sub('''void
IOAudio2Device::micPull(int16_t *dst, uint32_t m)
{''', '''/* lavender DIAG (mk_micdump.py) */
extern "C" void lv_usb_shot_raw(uint64_t pa, uint32_t w, uint32_t h, uint32_t stride);
extern "C" void sweet_dcache_flush(vm_offset_t addr, unsigned length);
#define MD_CH   (1u << 20)
#define MD_N    4u
#define MD_MIN(a, b) ((a) < (b) ? (a) : (b))
static uint8_t *s_md_va[MD_N];
static uint64_t s_md_pa[MD_N];
static uint32_t s_md_n, s_md_len, s_md_on, s_md_tried, s_md_rate, s_md_nch;

extern "C" void
lv_mic_dump_cmd(const char *arg)
{
	while (*arg == ' ') {
		arg++;
	}
	uint32_t k = (uint32_t)(arg[0] - '0');
	uint32_t len = k < s_md_n && s_md_len > k * MD_CH ? MD_MIN(s_md_len - k * MD_CH, MD_CH) : 0;
	printf("LV MIC DUMP: chunk %u: %u bytes (%u bytes in all, %u Hz, %u channels, s16)\\n", k, len, s_md_len,
	    s_md_rate, s_md_nch);
	if (len != 0) {
		sweet_dcache_flush((vm_offset_t)s_md_va[k], MD_CH);
		lv_usb_shot_raw(s_md_pa[k], len, 1, len);
	}
}

void
IOAudio2Device::micPull(int16_t *dst, uint32_t m)
{
	micPull0(dst, m);
	if (!s_md_tried) {
		s_md_tried = 1;
		(void)PE_parse_boot_argn("lv_mic_dump", &s_md_on, sizeof(s_md_on));
		for (s_md_n = 0; s_md_on != 0 && s_md_n < MD_N; s_md_n++) {
			IOBufferMemoryDescriptor *b = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
			    kIODirectionInOut | kIOMemoryPhysicallyContiguous, MD_CH, 4096);
			if (b == NULL) {
				break;
			}
			s_md_va[s_md_n] = (uint8_t *)b->getBytesNoCopy();
			s_md_pa[s_md_n] = b->getPhysicalSegment(0, NULL, kIOMemoryMapperNone);
		}
		IOLog("LV MIC DUMP: %u chunks\\n", s_md_n);
	}
	s_md_rate = rate;
	s_md_nch = channels();
	const uint8_t *src = (const uint8_t *)dst;
	uint32_t len = m * s_md_nch * 2;
	while (len != 0 && s_md_len < s_md_n * MD_CH) {
		uint32_t c = s_md_len / MD_CH, o = s_md_len % MD_CH, k = MD_MIN(len, MD_CH - o);
		memcpy(s_md_va[c] + o, src, k);
		s_md_len += k;
		src += k;
		len -= k;
	}
}

void
IOAudio2Device::micPull0(int16_t *dst, uint32_t m)
{''')
open(p, 'w', newline='\n').write(s)

p = f'{t}/bsd/dev/sweet_usb.c'
s = open(p, newline='').read()
sub('''	} else if (strncmp(cmd, "lv:camraw", 9) == 0) {''', '''	} else if (strncmp(cmd, "lv:micdump", 10) == 0) {
		extern void lv_mic_dump_cmd(const char *arg);   /* lavender DIAG (mk_micdump.py) */
		lv_mic_dump_cmd(cmd + 10);
	} else if (strncmp(cmd, "lv:camraw", 9) == 0) {''')
open(p, 'w', newline='\n').write(s)
print('mk_micdump: ok')
