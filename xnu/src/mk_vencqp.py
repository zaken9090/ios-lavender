"""lavender: movies keep iOS's QP range (patch 1467).

iOS configures a movie's encoder with VBR at its bit rate and a "soft" QP range (18..41 for 1080p HEVC). Venus got
the bit rate alone; its VBR rate control then swung between ~350 KB frames and ~3 KB ones (QP at its maximum) in a
one-second rhythm, I frames included (25 KB): the recorded movies were smeared and blocky (dumped stream, run
vd1215c: PSNR ~23 dB against the encoder's input). Now a VBR session also gets the QP range
(HFI SESSION_QP_RANGE, I/P/B packed per byte as Linux's 1xx/3xx packet does): iOS's soft range, or
lv_venc_qpmin / lv_venc_qpmax (0 = iOS's; lv_venc_qpmax=52 = no range, the old way).

usage: python mk_vencqp.py XNU_TREE
"""
import sys

t = sys.argv[1]


def sub(p, old, new):
    s = open(p, newline='').read()
    assert s.count(old) == 1, (p, old[:70], s.count(old))
    open(p, 'w', newline='\n').write(s.replace(old, new))


sub(f'{t}/iokit/Kernel/arm/LavenderVenus.cpp', '''		ve_prop(e, 0x2006001, bitrate, 0, 0, 0, 2);     /* CONFIG_VENC_TARGET_BITRATE, layer 0 */''',
    '''		ve_prop(e, 0x2006001, bitrate, 0, 0, 0, 2);     /* CONFIG_VENC_TARGET_BITRATE, layer 0 */
		/* (mk_vencqp.py) the caller's QP range: qp = min | max << 8 */
		uint32_t qmin = qp & 0xff, qmax = (qp >> 8) & 0xff, bmin = 0, bmax = 0;
		(void)PE_parse_boot_argn("lv_venc_qpmin", &bmin, sizeof(bmin));
		(void)PE_parse_boot_argn("lv_venc_qpmax", &bmax, sizeof(bmax));
		qmin = bmin != 0 ? bmin : qmin;
		qmax = bmax != 0 ? bmax : qmax;
		if (qmin >= 1 && qmax <= 51 && qmin <= qmax) {
			ve_prop(e, 0x2005008, qmin | qmin << 8 | qmin << 16, qmax | qmax << 8 | qmax << 16, 0, 0, 3);
			LOG("ENC: QP range %u..%u", qmin, qmax);
		}''')

sub(f'{t}/iokit/Kernel/arm/LavenderVenus.cpp', '''fps == 0 || fps > 240 || qp > 51) {''',
    '''fps == 0 || fps > 240 || (bitrate == 0 && qp > 51)) {  /* (mk_vencqp.py) VBR: qp is the range */''')

p = f'{t}/iokit/Kernel/arm/LavenderAve.cpp'
sub(p, '''	fFlags = (fTile ? LV_VENC_ALLINTRA : 0u) | gop << 16;
	if (vbr) {''', '''	fFlags = (fTile ? LV_VENC_ALLINTRA : 0u) | gop << 16;
	if (vbr) {                              /* (mk_vencqp.py) VBR: qp carries iOS's soft QP range */
		fQp = c->softmin >= 1 && c->softmax <= 51 && c->softmin <= c->softmax ? (c->softmin | c->softmax << 8) : 0;''')
print('mk_vencqp: ok')
