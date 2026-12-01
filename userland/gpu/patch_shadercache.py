"""lavender: Mesa's on-disk shader cache for backboardd (eagl.c; boot-arg glshadercache=0: off).

Long frames when an app opens are partly shader compiles (tl: long f ... gl 88-155 ms with no uploads, runs ao1b):
CoreAnimation's programs are linked when first needed, every boot. With Mesa built with the shader cache
(userland.yml: -Dshader-cache=enabled, zlib) and ir3's cache keyed by the library's Mach-O LC_UUID
(userland/mesa/freedreno-darwin-shadercache.patch), compiled variants are kept on disk across boots. eagl puts
MESA_SHADER_CACHE_DIR (unless set) to the first of a few directories it can create a file in, and says which.

usage: python patch_shadercache.py EAGL_C   (userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''		if (strstr(arguments, "gltc=0") == NULL) {
			/* lavender: Mesa's driver half on its own thread (patch_tc.py) */''', '''		if (strstr(arguments, "glshadercache=0") == NULL && getenv("MESA_SHADER_CACHE_DIR") == NULL) {
			/* lavender (patch_shadercache.py): compiled shaders kept across boots, where a file can be made */
			static const char *const dirs[] = { "/private/var/mobile/Library/Caches/com.apple.backboardd/lv-shaders",
			                                    "/private/var/tmp/lv-shaders", "/private/var/root/Library/Caches/lv-shaders" };
			const char *chosen = NULL;

			for (unsigned i = 0; i < sizeof(dirs) / sizeof(dirs[0]) && chosen == NULL; i++) {
				char probe[256];
				int fd;

				(void)mkdir(dirs[i], 0755);
				snprintf(probe, sizeof(probe), "%s/.probe", dirs[i]);
				if ((fd = open(probe, O_CREAT | O_WRONLY, 0644)) >= 0) {
					close(fd);
					chosen = dirs[i];
				}
			}
			if (chosen != NULL) {
				setenv("MESA_SHADER_CACHE_DIR", chosen, 0);
				setenv("MESA_SHADER_CACHE_MAX_SIZE", "64M", 0);
			}
			say("redwood-gl: shader cache: %s''' + NL + '''", chosen != NULL ? chosen : "no writable directory - off");
		}
		if (strstr(arguments, "gltc=0") == NULL) {
			/* lavender: Mesa's driver half on its own thread (patch_tc.py) */''')

sub('''#include <dlfcn.h>
''', '''#include <dlfcn.h>
#include <fcntl.h>                      /* lavender: patch_shadercache.py */
#include <sys/stat.h>
''')

open(path, 'w', newline='\n').write(s)
print('ok')
