"""lavender: Venus video codec, stage 2 - a test decode in the kernel (patch 1323, on top of 1322).

docs/VIDEO-PLAN.md step 2. lv_venus=6 runs stage 1 (HFI up) and then one H.264 decode session on a
built-in stream: 4 frames 128x128 (ffmpeg testsrc, x264 baseline, no B frames, SEI removed; made with

  ffmpeg -f lavfi -i testsrc=size=128x128:rate=30 -frames:v 4 -c:v libx264 -profile:v baseline -bf 0 \
         -g 30 -bsf:v filter_units=remove_types=6 -pix_fmt yuv420p t.h264

so nothing is downloaded). Each decoded NV12 frame is CRC32-checked against ffmpeg's own decode of the
same stream (full frame and Y plane), and the decode time per frame is logged.

HFI 3xx session (Linux mainline venus vdec + hfi_cmds for 3xx):
  SYS_SESSION_INIT (decoder, H.264) -> FRAME_SIZE in (out: "unsupported buffer type"), UNCOMPRESSED_FORMAT_SELECT
  out NV12, BUFFER_ALLOC_MODE out dynamic -> GET_PROPERTY buffer requirements -> BUFFER_COUNT_ACTUAL in/out,
  BUFFER_SIZE_ACTUAL out -> SET_BUFFERS for every internal buffer (scratch/persist) and, static mode,
  the output buffers -> LOAD_RESOURCES -> START -> FTB all outputs -> ETB SPS+PPS (CODECCONFIG), one ETB
  per frame (ENDOFFRAME), an empty EOS ETB -> FBDs (re-queued) -> STOP, RELEASE_RESOURCES, SESSION_END.
  The SESSION_SEQUENCE_CHANGED event (data: sufficient resources) gets SESSION_CONTINUE (as Linux after a
  reconfig); the firmware holds the first frame until then.
Stage-1 defaults changed by what the decode needed (runs vd1-vd4): the decode core's GDSC stays under software
control (lv_venus_hwctl=0: with HW_CONTROL, as Linux has it, the firmware hung at its first core job), the core
clock root goes to GPLL0/4.5 = 133 MHz (lv_venus_rcg=0x508, Linux's lowest step; 0 leaves XO), and all 20 Venus
streams get an SMR (lv_venus_nsid=20).
  All buffers come from the modem pool (Normal NC, below 4 GB, identity SMMU bank of stage 1).

boot-args: lv_venus=6; lv_venus_dyn=0 static output buffers (SET_BUFFERS; the firmware says "Invalid 2 buffer"),
           default 1 dynamic;
           lv_venus_cont=0 no SESSION_CONTINUE on the sequence event (default 1).

usage: python mk_venus2.py XNU_TREE
"""
import sys

tree = sys.argv[1]
VENUS = f'{tree}/iokit/Kernel/arm/LavenderVenus.cpp'

# the test stream (2036 bytes) and the NAL chunks fed one per ETB: SPS+PPS, IDR, P, P, P
T264 = (
    '000000016742c00bd902046c0440000003004000000f03c50a920000000168cb83cb200000016588840bf2628000abcf'
    '87ff778f048280018fe0019b7fcaf900105756506a6ef985271a02340d0412b81c2000320610097007a4b03715e60019'
    '1faafeac15b82a7226039473df7917f1b14000c67802349cce82333a14965eb87f1ff080043bc706000440004154b600'
    'b9984c779e1908ad01f4f5c015df7fbfc0c017319882a6780af48296d002ffe7ddf5fb7ef6c38b8088fff0d4018bd90d'
    '6cde826471b6ce3a4d0a938305047c21128008200008020000806aac43b4a1c6dfbd10023be5fe91561825fe211fff0d'
    '407011cb0896ff038101decb612000b80008438820004838119d2c061003e386117fb5faf96165d87faeabe071e36dcb'
    '1ef5c74baefe230c20010cd038200040004010906bf845806d33f12f11e1146f9f3dabd6d8329614a8004fef24544781'
    '1c32e7cf029fbbbace1f382eb8f8a0005bc01065a0aa9ee5fc180109baf99fbf7f6af52c7d1e101000749c10001f0001'
    '03b1809870cb8be027ef931bf0381a8c9b01a4a9c01ccc01b29e4e469a1104a2800099c460000889a1800026a0bfff66'
    'c2809b8002ba4999b42cabba0fd695a58a744eff0007a1e5b264a9fbfffde1c88a5ffc80aca5146c3f01fbd8b87c0fde'
    '7c205c4404000503059500769183531e8f33cc53a0a8b494c1103bd6e110e0f800116074384843ffec1582314f8c1880'
    '00442c800cb730e0196e62c00309e001865c03ff608a1f1bddf1c699c0726449838dc30ffec15d788a8c00e58026841c'
    '01342401b2e4381b2e639981fc360b011620fc266a03f7b3a5c7e9025000080000a100114002c1ef01b287095605e300'
    '43b11e0ad5053b45d1f90640239b7213fa1d3d84cdf001f32d7b5305f740f046bb8da1757ea186ebb1fffffb059f973f'
    '93677eff6b48b66fc4e0010eadbd126ef1cc735a889f77feb56691fe88ff773c3e959a47e93feee00029a2d686a9f67f'
    'fe0c53052280019882e3b148c523148c5233305a33305a34f4f4f14f5fcd642500c3fb0570851ec7c421c6981c0512e0'
    'e4500e0289707228090601dfb878300efdcc34a7c128c280a0001f69afd24cbff07c4d13b3c92c6df0618059751db020'
    '4fb1d91153756fe5adf087e13e9cc735444f95ff9fc4912f15e9e15fe0c13e29829eaeeee662ccc5a7a7a7c3ffc760b8'
    '13000220b3e33a1f61ed989e0be15b294212a8557fbe34d23278ba2af93316bb2ba7e9b8400476b02000201492383572'
    'f81d339629827bbfbf7c704a7c36120455e00a642f652f46dce6ebbd3474d5ffdf843e1fe080981c0200a5a0c5304f5f'
    'ad53d3d3c30c1200090239aca1164905cf20008208b8400018056dc007a092104f655277fffefc172228f2ddad8d4e7f'
    '87840022146840004420a6e1e334bf0e43125f4c12fffff609c1037f80e000440c16c267a7d299e2c403808c692999e0'
    '00c003933a72de45de813ec774454dd5bf9053cd32fd33fdd6f8c375d8fffffe2984654658d4b552f1d96dd14f2a2ad5'
    '4b552f1a965152c532ca8ab28a96aa5eed1a9629e645595b961d4e5eaa5bb453231195cadcb2b72f97453cc9d6cb5b2f'
    'ff6b7b5ac2810809c134845fbe81585793332bffee0014d16b4354fb3fff07c334549ac3df37c0f88443087e1a389000'
    '3ddf0fefbc487e2000400040360e0004800040722e2e2e2e298a6298a7f8ffe83450742e29e20793e090002b06000340'
    '0020034068b0d05eb553868270a9665871fffe83510f10fc40f5c40010121c0020001007f658ec518ca15092962260ad'
    'a3c2d40e218190080007400040320f072c1960c506283e667187ffd06885e201f88078807e1a0300683000130091ab74'
    '2ab7412aa45b52c658c518a3ffffa0d141e0f8af13e27f18000521a000600020013dc9ee3b03e0d01758f21282aad8d4'
    '870fff0d4fc49f89f7c3000100c01c0640c0006f65ca4e55dcb32c18acb061d1e16a072100e8018000e0000806c1d0a4'
    '815240a961961cfb7e1807ff0d100722203cb14defc652964196f0d03000100881a01800080c83572c3a672fc0e44d2c'
    '3d14bf8000281af8741a8d4c0052c005bb5d769aeff7e13df7136ff57b5b31fb9bf9c03f74bf871da82012140508000f'
    '001470258034bd3e1b3f7ef804a3965c71e860177e1ee2a323d01ec78700080758eaab01e840f2d5730fb2df01ed0172'
    '19a57f82475338200090282020002c00020c06b081872c3a872c008fee4df833022eb8097a06037ea8a8000400e29080'
    '00803f960047f3937e0310576ea1c6b50704673de1faafc6c078880b2d3e4bf00265ec98ecca3137fffb7c2b9c9ddfbf'
    'c2090e000203c1200020080017838273cb0e237961c227a4389fdaf0e99cb0e8de5a69b9f86001ff43a01d33c054157f'
    '4e2eb961afcb7f01c0214e26580c00780008568d000100600e0043192c3800410e97808a131c662aeed3ccb363df8800'
    '007deef52074656af23d2f9526cb0466e8f840040ab0382000807241bc4092586b3c02aa90b58e0bbefe0e44496404c6'
    '9601b8b5201005d3e01554b5c194055bfb93b8165fc35800cdbfabfeff000fa7d7d1e572ef4b0891dc0721f7f0680181'
    '0000808000180c015006f882aaff3c3803381cbe51d6210ed5029a6c2114307fc3fff0d14074650496f9edde12107242'
    '40004074000400289be41134b0e44497f000000001419a3817e2f153e1088f1196217f9e69bcde228107b93c4513b920'
    '98b7bdeedcde4afd1119c000000001419a5405786ae17cdf37cd41e9fcdf3519fcd459fc956f2565110ce00000000141'
    '9a6027c18e4f928113f9be6f9be6f9be6af4464e'
)
CHUNKS = [(0, 35, 0x80), (35, 1902, 0x10), (1937, 42, 0x10), (1979, 32, 0x10), (2011, 25, 0x10)]
CRC = [0x47f75ea8, 0x323f7b7b, 0x6c036ae1, 0xc0d26586]          # whole NV12 frame (24576 bytes)
YCRC = [0xae3de6a0, 0xed847461, 0xc3e4e0b2, 0x1d59ec2e]         # Y plane (16384 bytes)


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


data = bytes.fromhex(T264)
assert len(data) == 2036 and sum(c[1] for c in CHUNKS) == len(data)
rows = ',\n'.join('\t' + ', '.join(f'0x{b:02x}' for b in data[i:i + 16]) for i in range(0, len(data), 16))
chunks = ', '.join(f'{{ {o}, {n}, {f:#x} }}' for o, n, f in CHUNKS)

STAGE2 = r'''
/* ---------------------------------------------------------------- stage 2: test decode (mk_venus2.py) */

#define VSID                0x4c560001u         /* our session cookie */
#define T_W                 128
#define T_H                 128
#define T_FRAME             (T_W * T_H * 3 / 2) /* NV12, stride 128, 128 lines: planes packed */
#define T_FRAMES            4
#define MAX_OUT             32

static const uint8_t t264[] = {
@ROWS@
};
static const struct { uint16_t off, len; uint32_t flags; } t264_chunk[] = { @CHUNKS@ };
static const uint32_t t264_crc[T_FRAMES] = { @CRC@ };
static const uint32_t t264_ycrc[T_FRAMES] = { @YCRC@ };

struct vreq {
	uint32_t type, size, region, hold, cmin, cactual, contig, align;
};
static struct vreq s_req[12];
static unsigned s_nreq, s_nout, s_ebd, s_fbd, s_ok, s_events;
static uint32_t s_want, s_herr, s_out_pa[MAX_OUT], s_out_size;
static uint8_t *s_out_va[MAX_OUT];
static bool s_hit, s_eos, s_cont = true, s_requeue;   /* 18 outputs for 4 frames: no re-queue (references) */
static uint64_t s_t_etb[T_FRAMES + 2], s_t_start;

static uint32_t
crc32b(const volatile uint8_t *p, uint32_t n)
{
	uint32_t c = ~0u;
	for (uint32_t i = 0; i < n; i++) {
		c ^= p[i];
		for (int k = 0; k < 8; k++) {
			c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1)));
		}
	}
	return ~c;
}

static unsigned
us_since(uint64_t t)
{
	uint64_t ns;
	absolutetime_to_nanoseconds(mach_absolute_time() - t, &ns);
	return (unsigned)(ns / 1000);
}

static void
ftb(unsigned i)
{
	uint32_t c[11] = { 44, 0x211005, VSID, 0 /* stream 0 = OUTPUT */, 0, s_out_size, 0, i, s_out_pa[i], 0, 0 };
	cmd_write(c);
}

static void
fbd(const uint32_t *p, uint32_t dw)
{
	if (dw < 24) {
		LOG("t=%u FBD too short (%u bytes)", ms(), p[0]);
		return;
	}
	uint32_t addr = p[23], filled = p[13], flags = p[8];
	int idx = -1;
	for (unsigned i = 0; i < s_nout; i++) {
		if (s_out_pa[i] == addr) {
			idx = (int)i;
		}
	}
	uint32_t crc = 0, ycrc = 0;
	unsigned n = s_fbd;
	if (idx >= 0 && filled >= T_FRAME) {
		crc = crc32b(s_out_va[idx], T_FRAME);
		ycrc = crc32b(s_out_va[idx], T_W * T_H);
	}
	bool ok = filled != 0 && n < T_FRAMES && crc == t264_crc[n];
	LOG("t=%u FBD: buf %d (%#x) error %#x flags %#x filled %u off %u %ux%u pic %#x tag %u/%u ts %u, %u us after its ETB:"
	    " crc %#x y %#x (want %#x y %#x) %s", ms(), idx, addr, p[5], flags, filled, p[14], p[15], p[16], p[22], p[19], p[21],
	    p[7], n < T_FRAMES ? us_since(s_t_etb[n + 1]) : 0, crc, ycrc, n < T_FRAMES ? t264_crc[n] : 0,
	    n < T_FRAMES ? t264_ycrc[n] : 0, filled == 0 ? "(empty)" : ok ? "MATCH" : "differs");
	if (filled != 0 && !ok && idx >= 0) {
		const volatile uint8_t *b = s_out_va[idx];
		LOG("  Y[0..15] %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x;"
		    " UV[16384..] %02x %02x %02x %02x %02x %02x %02x %02x", b[0], b[1], b[2], b[3], b[4], b[5], b[6], b[7], b[8],
		    b[9], b[10], b[11], b[12], b[13], b[14], b[15], b[16384], b[16385], b[16386], b[16387], b[16388], b[16389],
		    b[16390], b[16391]);
	}
	if (filled != 0) {
		s_fbd++;
		s_ok += ok;
	}
	if (flags & 1) {
		s_eos = true;
	} else if (s_requeue && idx >= 0) {
		ftb((unsigned)idx);
	}
}

/* messages of our session (from drain) */
static bool
sess_msg(const uint32_t *p, uint32_t dw)
{
	switch (p[1]) {
	case 0x221007:                          /* EBD: error, offset, filled, input tag, buffer */
		s_ebd++;
		if (p[3] != 0) {
			LOG("t=%u EBD error %#x (tag %u)", ms(), p[3], dw > 6 ? p[6] : 0);
		}
		break;
	case 0x221008:
		fbd(p, dw);
		break;
	case 0x221009:                          /* PROPERTY_INFO: num, property, data */
		if (dw > 4 && p[4] == 0x202001) {
			s_nreq = 0;
			for (uint32_t i = 5; i + 8 <= dw && s_nreq < 12; i += 8) {
				memcpy(&s_req[s_nreq++], &p[i], sizeof(struct vreq));
			}
		} else {
			LOG("session property %#x (%u bytes)", dw > 4 ? p[4] : 0, p[0]);
		}
		break;
	case 0x21001:                           /* EVENT: id, data 1, data 2, ext data */
		s_events++;
		LOG("t=%u session EVENT %#x data %#x %#x ext %08x %08x %08x %08x %08x %08x", ms(), p[3], p[4], p[5],
		    dw > 6 ? p[6] : 0, dw > 7 ? p[7] : 0, dw > 8 ? p[8] : 0, dw > 9 ? p[9] : 0, dw > 10 ? p[10] : 0,
		    dw > 11 ? p[11] : 0);
		/* SESSION_SEQUENCE_CHANGED, data 1 = sufficient (0x1000001) or not: the firmware waits for CONTINUE */
		if (p[3] == 0x1000003 && s_cont) {
			uint32_t c[3] = { 12, 0x21100d, VSID };
			cmd_write(c);
			LOG("t=%u sequence changed (%s resources): SESSION_CONTINUE sent", ms(),
			    p[4] == 0x1000001 ? "sufficient" : "INSUFFICIENT");
		}
		break;
	default:
		LOG("t=%u session reply %#x error %#x (%u bytes)", ms(), p[1], dw > 3 ? p[3] : 0, p[0]);
		break;
	}
	if (p[1] == s_want) {
		s_hit = true;
		s_herr = dw > 3 ? p[3] : 0;
	}
	return true;
}

static void
settle(unsigned n)
{
	for (unsigned i = 0; i < n; i++) {
		IOSleep(1);
		drain();
	}
}

static bool
sess_cmd(const uint32_t *c, uint32_t want, bool check, const char *what)
{
	s_want = want;
	s_hit = false;
	if (!cmd_write(c)) {
		return false;
	}
	for (unsigned n = 0; n < 1000 && !s_hit; n++) {
		IOSleep(1);
		drain();
	}
	s_want = 0;
	if (!s_hit) {
		LOG("t=%u %s: NO ANSWER (cmd rd %u wr %u)", ms(), what, qh(0)->read_idx, qh(0)->write_idx);
		sfr_log();
		return false;
	}
	if (check && s_herr != 0) {
		LOG("t=%u %s: error %#x", ms(), what, s_herr);
		return false;
	}
	LOG("t=%u %s done", ms(), what);
	return true;
}

static void
setprop(uint32_t ptype, uint32_t a, uint32_t b, uint32_t c, unsigned nargs)
{
	uint32_t p[8] = { 20 + 4 * nargs, 0x11001, VSID, 1, ptype, a, b, c };
	cmd_write(p);
}

/* pool memory: zeroed, Normal NC, below 4 GB; aligned, its 32-bit device address in *pa */
static uint8_t *
dma_alloc(uint32_t size, uint32_t align, uint32_t *pa)
{
	uint64_t p = 0;
	align = MAX(align, 4096u);
	uint8_t *va = (uint8_t *)topaz_pool_alloc((uint64_t)size + align, &p);
	if (va == NULL) {
		return NULL;
	}
	uint64_t a = (p + align - 1) & ~((uint64_t)align - 1);
	*pa = (uint32_t)a;
	return va + (a - p);
}

static const struct vreq *
req_of(uint32_t type)
{
	for (unsigned i = 0; i < s_nreq; i++) {
		if (s_req[i].type == type) {
			return &s_req[i];
		}
	}
	return NULL;
}

static bool
test_decode(void)
{
	uint32_t dyn = 1, cont = 1;
	PE_parse_boot_argn("lv_venus_dyn", &dyn, sizeof(dyn));
	PE_parse_boot_argn("lv_venus_cont", &cont, sizeof(cont));
	s_cont = cont != 0;
	LOG("t=%u TEST DECODE: H.264 %ux%u, %u frames, %u bytes; output buffers %s", ms(), T_W, T_H, T_FRAMES,
	    (unsigned)sizeof(t264), dyn ? "dynamic" : "static");
	IOSleep(300);

	const uint32_t init[] = { 20, 0x10007, VSID, 2 /* decoder */, 0x2 /* H.264 */ };
	if (!sess_cmd(init, 0x20006, true, "SESSION_INIT")) {
		return false;
	}
	setprop(0x1001, 1, T_W, T_H, 3);            /* FRAME_SIZE, input */
	setprop(0x1003, 2, 0x2, 0, 2);              /* UNCOMPRESSED_FORMAT_SELECT: output NV12 */
	if (dyn) {
		setprop(0x201008, 2, 0x1000003, 0, 2);  /* BUFFER_ALLOC_MODE: output dynamic */
	}
	settle(20);
	const uint32_t gp[] = { 20, 0x211009, VSID, 1, 0x202001 };
	if (!sess_cmd(gp, 0x221009, false, "GET buffer requirements") || s_nreq == 0) {
		return false;
	}
	for (unsigned i = 0; i < s_nreq; i++) {
		const struct vreq *r = &s_req[i];
		LOG("  req type %#x size %#x region %#x hold %u min %u actual %u contig %u align %#x", r->type, r->size,
		    r->region, r->hold, r->cmin, r->cactual, r->contig, r->align);
	}
	const struct vreq *rin = req_of(1), *rout = req_of(2);
	if (rin == NULL || rout == NULL) {
		LOG("no input/output buffer requirements");
		return false;
	}
	uint32_t in_size = (MAX(rin->size, 4096u) + 0xfff) & ~0xfffu;
	uint32_t in_n = MAX(rin->cactual, 1u);
	s_out_size = (MAX(rout->size, (uint32_t)T_FRAME) + 0xfff) & ~0xfffu;
	s_nout = MIN(MAX(rout->cactual, (uint32_t)T_FRAMES), (uint32_t)MAX_OUT);
	setprop(0x201001, 1, in_n, 0, 2);           /* BUFFER_COUNT_ACTUAL, input */
	setprop(0x201001, 2, s_nout, 0, 2);         /* BUFFER_COUNT_ACTUAL, output */
	setprop(0x20100c, 2, s_out_size, 0, 2);     /* BUFFER_SIZE_ACTUAL, output */
	settle(20);

	/* internal buffers: scratch, scratch 1/2, persist, persist 1 */
	static const uint32_t itypes[] = { 0x1000001, 0x1000005, 0x1000006, 4, 5 };
	uint32_t ikb = 0;
	for (unsigned k = 0; k < sizeof(itypes) / sizeof(itypes[0]); k++) {
		const struct vreq *r = req_of(itypes[k]);
		if (r == NULL || r->size == 0) {
			continue;
		}
		uint32_t size = (r->size + 0xfff) & ~0xfffu, cnt = MAX(r->cactual, 1u);
		for (uint32_t j = 0; j < cnt; j++) {
			uint32_t pa = 0;
			if (dma_alloc(size, r->align, &pa) == NULL) {
				LOG("no pool memory for internal buffer %#x (%#x bytes)", r->type, size);
				return false;
			}
			const uint32_t sb[] = { 36, 0x11002, VSID, r->type, size, 0, size, 1, pa };
			cmd_write(sb);
			ikb += size / 1024;
		}
	}
	LOG("t=%u internal buffers: %u KB", ms(), ikb);
	settle(20);

	/* output and input buffers */
	for (unsigned i = 0; i < s_nout; i++) {
		s_out_va[i] = dma_alloc(s_out_size, rout->align, &s_out_pa[i]);
		if (s_out_va[i] == NULL) {
			LOG("no pool memory for output buffer %u", i);
			return false;
		}
	}
	uint32_t in_pa = 0;
	uint8_t *in_va = dma_alloc(in_size, rin->align, &in_pa);
	if (in_va == NULL) {
		LOG("no pool memory for the input buffer");
		return false;
	}
	LOG("t=%u %u output buffers of %#x at %#x.., input %#x at %#x", ms(), s_nout, s_out_size, s_out_pa[0], in_size, in_pa);
	if (!dyn) {
		uint32_t sb[9 + 2 * MAX_OUT] = { 36 - 4 + 8 * s_nout, 0x11002, VSID, 2, s_out_size, 0, s_out_size, s_nout };
		for (unsigned i = 0; i < s_nout; i++) {
			sb[8 + 2 * i] = s_out_pa[i];
			sb[9 + 2 * i] = 0;
		}
		cmd_write(sb);
		settle(20);
	}
	const uint32_t load[] = { 12, 0x211001, VSID }, start[] = { 12, 0x211002, VSID };
	if (!sess_cmd(load, 0x221001, true, "LOAD_RESOURCES") || !sess_cmd(start, 0x221002, true, "START")) {
		return false;
	}
	for (unsigned i = 0; i < s_nout; i++) {
		ftb(i);
	}
	settle(5);

	s_t_start = mach_absolute_time();
	unsigned nchunk = sizeof(t264_chunk) / sizeof(t264_chunk[0]);
	for (unsigned i = 0; i <= nchunk; i++) {
		uint32_t len = i < nchunk ? t264_chunk[i].len : 0, flags = i < nchunk ? t264_chunk[i].flags : 0x1;
		if (len != 0) {
			memcpy(in_va, t264 + t264_chunk[i].off, len);
		}
		__asm__ volatile ("dsb sy" ::: "memory");
		unsigned before = s_ebd;
		if (i < T_FRAMES + 2) {
			s_t_etb[i] = mach_absolute_time();
		}
		const uint32_t etb[] = { 60, 0x211004, VSID, 0, i * 33333, flags, 0, 0, 0, in_size, len, i, in_pa, 0, 0 };
		cmd_write(etb);
		unsigned n;
		for (n = 0; n < 1000 && s_ebd == before; n++) {
			IOSleep(1);
			drain();
		}
		LOG("t=%u ETB %u (%u bytes, flags %#x): %s after %u us", ms(), i, len, flags, s_ebd != before ? "EBD" : "NO EBD",
		    us_since(s_t_etb[MIN(i, (unsigned)T_FRAMES + 1)]));
		if (s_ebd == before) {
			sfr_log();
			break;
		}
	}
	for (unsigned n = 0; n < 2000 && !s_eos && s_fbd < T_FRAMES; n++) {
		IOSleep(1);
		drain();
	}
	settle(50);
	LOG("t=%u TEST DECODE: %u of %u frames MATCH ffmpeg (%u FBDs, %u EBDs, %u events, eos %u), %u us in all", ms(), s_ok,
	    T_FRAMES, s_fbd, s_ebd, s_events, s_eos, us_since(s_t_start));

	const uint32_t stop[] = { 12, 0x211003, VSID }, rel[] = { 12, 0x21100c, VSID }, end[] = { 12, 0x10008, VSID };
	(void)(sess_cmd(stop, 0x221003, true, "STOP") && sess_cmd(rel, 0x22100a, true, "RELEASE_RESOURCES"));
	(void)sess_cmd(end, 0x20007, true, "SESSION_END");
	sfr_log();
	LOG("t=%u TEST DECODE %s", ms(), s_ok == T_FRAMES ? "PASSED" : "FAILED");
	return s_ok == T_FRAMES;
}
'''
STAGE2 = (STAGE2.replace('@ROWS@', rows).replace('@CHUNKS@', chunks)
          .replace('@CRC@', ', '.join(f'{c:#010x}' for c in CRC)).replace('@YCRC@', ', '.join(f'{c:#010x}' for c in YCRC)))

# session messages go to sess_msg; drain is above the stage-2 code, so declare it first
patch(VENUS, '''	uint32_t hwctl = 1;''', '''	uint32_t hwctl = 0;     /* vd1-vd3: HW_CONTROL (as Linux) hung the firmware at the first core job */''')
patch(VENUS, '''	uint32_t cfg = 0;
	if (PE_parse_boot_argn("lv_venus_rcg", &cfg, sizeof(cfg)) && cfg != 0) {''', '''	uint32_t cfg = 0x508;   /* GPLL0 / 4.5 = 133 MHz, Linux's lowest; 0 = leave the boot's (XO) */
	PE_parse_boot_argn("lv_venus_rcg", &cfg, sizeof(cfg));
	if (cfg != 0) {''')
patch(VENUS, '''	uint32_t nsid = 18;''', '''	uint32_t nsid = 20;     /* all of them: vd2-vd4 with 20 were fine (the vn4 hang was elsewhere) */''')
patch(VENUS, '''static uint32_t pkt[3072];
static bool got_init, got_version;
''', '''static uint32_t pkt[3072];
static bool got_init, got_version;
static bool sess_msg(const uint32_t *p, uint32_t dw);
static void sfr_log(void);
''')
patch(VENUS, '''		switch (pkt[1]) {
		case 0x20001:                           /* SYS_INIT done''', '''		if (dw > 2 && pkt[2] == 0x4c560001u && sess_msg(pkt, dw)) {
			continue;                       /* our test session (stage 2) */
		}
		switch (pkt[1]) {
		case 0x20001:                           /* SYS_INIT done''')
patch(VENUS, '''
/* ---------------------------------------------------------------- start */
''', STAGE2 + '''
/* ---------------------------------------------------------------- start */
''')
patch(VENUS, '''	IOSleep(500);
	(void)hfi_start();
}''', '''	IOSleep(500);
	if (!hfi_start() || level < 6) {
		return;
	}
	IOSleep(500);
	(void)test_decode();
}''')
patch(VENUS, ''' * Power, firmware through TrustZone (PAS 9), MMSS SMMU identity for the Venus streams, HFI 3xx SYS_INIT.
''', ''' * Power, firmware through TrustZone (PAS 9), MMSS SMMU identity for the Venus streams, HFI 3xx SYS_INIT.
 * Stage 2 (xnu/src/mk_venus2.py, lv_venus=6): one H.264 test decode session, CRC-checked.
''')
print('ok')
