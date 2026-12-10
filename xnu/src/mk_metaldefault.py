r"""lavender: the Metal driver is named by default (patch 1359).

xnu 1226 names LVMetal.bundle on the IOAcceleratorES service only with boot-arg lv_metal_plugin=LVMetal, and
no boot since 2026-12-03 had it: SpringBoard ran without a Metal device. ImageIO then cannot read PaperBoardUI's
ATX snapshots (METAL-PLAN, 2026-12-03): the wallpaper overlay of the switcher's cards is the ASTC error colour
blurred - a flat (0.7 0.3 0.7), the cards behind tinted pink (runs ua1210a/b, 2026-12-10: the 846 x 1827 ASTC
texture all b34db3) - and app snapshots are flat. With the device the overlay is the wallpaper's blur (4d84b3,
run mt1210a) and, with LVMetal's kernels running (userland: lv_metal_compute default on), the cards hold the
apps' content (run mt1210d).

Now: the plugin is LVMetal whenever the payload brings the bundle (LVMetal + LVMetal.plist, installed by
mk_metalinstall.py). lv_metal_plugin=0 names none (as before this patch); lv_metal_plugin=NAME another bundle.

usage: python mk_metaldefault.py XNU_TREE   (after mk_blcurve.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''extern "C" int sweet_console_muted;     /* osfmk/console/serial_console.c */
''', '''extern "C" int sweet_console_muted;     /* osfmk/console/serial_console.c */
extern "C" const uint8_t *lavender_fw(const char *name, uint32_t *size);     /* TopazRpm.cpp (mk_metaldefault.py) */
''')

sub('''			char plugin[64] = "", cls[64] = "LVMetalDevice";
			if (PE_parse_boot_argn("lv_metal_plugin", plugin, sizeof(plugin)) && plugin[0] != 0) {
''', '''			/*
			 * lavender (mk_metaldefault.py): LVMetal whenever the payload brings its bundle;
			 * lv_metal_plugin=0 names none, lv_metal_plugin=NAME another bundle.
			 */
			char plugin[64] = "", cls[64] = "LVMetalDevice", asked[64] = "";
			uint32_t lvm = 0;
			if (lavender_fw("LVMetal", &lvm) != NULL && lavender_fw("LVMetal.plist", &lvm) != NULL) {
				strlcpy(plugin, "LVMetal", sizeof(plugin));
			}
			if (PE_parse_boot_argn("lv_metal_plugin", asked, sizeof(asked))) {
				strlcpy(plugin, strcmp(asked, "0") == 0 ? "" : asked, sizeof(plugin));
			}
			if (plugin[0] != 0) {
''')
open(path, 'w', newline='').write(s)
print('mk_metaldefault: ok')
