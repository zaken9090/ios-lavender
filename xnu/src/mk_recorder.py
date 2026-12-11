"""lavender: MediaToolbox's capture servers back (patch 1382) - lv_recorder=1.

The first project's root tweaks wrote StartRecorderServer=false into MediaToolbox's three
SubServerConfiguration.plist files (D22, D221, Default): without a GPU the camera filter prewarm called a NULL
OpenGL function and mediaserverd crash-looped. With that key false mediaserverd never starts CMCapture's
servers (capture source, session, viewfinder, flashlight, ...), so nothing checks in
com.apple.coremedia.flashlight and a SpringBoard that believes in a flash (MobileGestalt camera-flash) waits
for it forever on its main thread.

lv_recorder=1: the kernel removes the StartRecorderServer key from those files at install time (the original
iOS files do not have it), keeping each old file once as <path>.lv-orig; lv_rootrestore=1 puts them back.

usage: python mk_recorder.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


F = f'{tree}/bsd/dev/topaz_fw.c'
patch(F, '''		if (0) {
		} else if (mgreset == 3 && lv_exists(LV_MG ".lv-new")) {''', '''		{
			/* lavender (xnu/src/mk_recorder.py): lv_recorder=1 drops the root tweak StartRecorderServer=false */
			static const char *const ssc[] = {
				"/System/Library/Frameworks/MediaToolbox.framework/D22/SubServerConfiguration.plist",
				"/System/Library/Frameworks/MediaToolbox.framework/D221/SubServerConfiguration.plist",
				"/System/Library/Frameworks/MediaToolbox.framework/Default/SubServerConfiguration.plist",
			};
			static const char key[] = "<key>StartRecorderServer</key>";
			uint32_t rec = 0;
			PE_parse_boot_argn("lv_recorder", &rec, sizeof(rec));
			for (unsigned i = 0; rec != 0 && !restore && i < sizeof(ssc) / sizeof(ssc[0]); i++) {
				void *data = NULL;
				size_t len = 0;
				if (topaz_fw_read(ssc[i], &data, &len) != 0) {
					continue;
				}
				char *t = (char *)data;
				char *k = len > sizeof(key) ? strnstr(t, key, len) : NULL;
				char *v = k != NULL ? k + sizeof(key) - 1 : NULL;
				while (v != NULL && v < t + len && (*v == ' ' || *v == '\\t' || *v == '\\n' || *v == '\\r')) {
					v++;
				}
				size_t vl = 0;
				if (v != NULL && v + 8 <= t + len && memcmp(v, "<false/>", 8) == 0) {
					vl = 8;
				} else if (v != NULL && v + 7 <= t + len && memcmp(v, "<true/>", 7) == 0) {
					vl = 7;
				}
				if (vl != 0) {
					char kept[112];
					snprintf(kept, sizeof(kept), "%s.lv-orig", ssc[i]);
					int kerr = lv_exists(kept) ? 0 : lv_copy(ssc[i], kept);
					/* the key's line goes: from the start of its line to the end of the value's line */
					char *a = k;
					while (a > t && (a[-1] == ' ' || a[-1] == '\\t')) {
						a--;
					}
					char *b = v + vl;
					while (b < t + len && (*b == ' ' || *b == '\\t' || *b == '\\r')) {
						b++;
					}
					if (b < t + len && *b == '\\n') {
						b++;
					}
					size_t nlen = len - (size_t)(b - a);
					memmove(a, b, (size_t)(t + len - b));
					int err = kerr == 0 ? lv_write(ssc[i], (const uint8_t *)t, nlen) : kerr;
					printf("LVINSTALL StartRecorderServer key out of %s: keep %d, write %d\\n", ssc[i], kerr, err);
				}
				topaz_fw_free(data, len);
			}
			if (restore) {
				for (unsigned i = 0; i < sizeof(ssc) / sizeof(ssc[0]); i++) {
					char kept[112];
					snprintf(kept, sizeof(kept), "%s.lv-orig", ssc[i]);
					if (lv_exists(kept)) {
						printf("LVINSTALL restore %s -> %d\\n", ssc[i], lv_copy(kept, ssc[i]));
					}
				}
			}
		}
		if (0) {
		} else if (mgreset == 3 && lv_exists(LV_MG ".lv-new")) {''')
print('mk_recorder: ok')
