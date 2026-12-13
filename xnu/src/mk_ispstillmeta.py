r"""lavender: the still's metadata has the frame's sections too (patch 1417).

The still's metadata buffer had one section, the bracket marks of section 2 (mk_ispstill.py), so the photo's
dictionary had no exposure time, ISO, white balance or lens position: nothing for EXIF, and the Live Photo's key
frame was the one frame the motion attachments processor refused (no CurrentFocusPosition).

It gets the sections of a preview frame now (mk_ispmeta.py, lv_isp_meta), with the output size of the still, and
the bracket marks go into that section 2. A buffer too small for them, or lv_isp_meta without bit 2, keeps the
old one-section layout.

usage: python mk_ispstillmeta.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (s.count(old), old[:60])
    s = s.replace(old, new)


sub('''	if (m != NULL && sm->allocSize >= 0x200) {
		bzero(m, 0x200);
		memcpy(m + 4, &now, 8);
		memcpy(m + 0xc, &fno, 4);
		uint32_t sections = 3, sec2 = 0x100;
		memcpy(m + 0x10, &sections, 4);         /* sections 0, 1 absent (offset 0) */
		memcpy(m + 0x14 + 4 * 2, &sec2, 4);
		m[sec2 + 0xc] = 1;                      /* bracketing capture */
		m[sec2 + 0xd] = 1;                      /* count */
		m[sec2 + 0xe] = 1;                      /* last */
		m[sec2 + 0xf] = 0;                      /* pre-bracketing */
		sweet_dcache_flush((vm_offset_t)m, 0x200);
		sweet_surface_touch(sm);
	}
''', '''	if (m != NULL && sm->allocSize >= 0x200) {
		bzero(m, 0x200);
		memcpy(m + 4, &now, 8);
		memcpy(m + 0xc, &fno, 4);
		/* lavender (mk_ispstillmeta.py): the sections of a frame, as the preview's; else section 2 alone */
		uint32_t offs[8] = { 0, 0, 0, 0, 0, 0, 0, 0 };
		uint32_t end = isp_meta_fill(m, (uint32_t)sm->allocSize, ISP_SEC_AT, w, h, offs);
		uint32_t sections = 8, sec2 = offs[2];
		if (sec2 == 0) {
			bzero(offs, sizeof(offs));
			sections = 3;
			sec2 = 0x100;
			end = 0x200;
			offs[2] = sec2;                 /* sections 0, 1 absent (offset 0) */
		}
		memcpy(m + 0x10, &sections, 4);
		memcpy(m + 0x14, offs, 4 * sections);
		m[sec2 + 0xc] = 1;                      /* bracketing capture */
		m[sec2 + 0xd] = 1;                      /* count */
		m[sec2 + 0xe] = 1;                      /* last */
		m[sec2 + 0xf] = 0;                      /* pre-bracketing */
		sweet_dcache_flush((vm_offset_t)m, end);
		sweet_surface_touch(sm);
	}
''')

open(path, 'w', newline='').write(s)
print('mk_ispstillmeta: ok')
