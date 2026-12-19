"""lavender DIAG: the first chroma row of the front camera's frames: from the VFE, from the CPP (removed afterwards)"""
import sys
p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''	for (int k = 0; !direct && k < (s_job.va2 != NULL ? 2 : 1); k++) {
''', '''	{
		static uint32_t told, at;
		if (!direct && front && told < 12 && at++ % 60 == 30) {
			told++;
			sweet_dcache_flush((vm_offset_t)srcc, 4 * fw);
			const uint8_t *const pl[3] = { srcc, pc, pc + (uint64_t)(sh / 2 - 2) * sw };
			static const char *const nm[3] = { "VFE first", "CPP first", "CPP last" };
			for (uint32_t i = 0; i < 3; i++) {
				char line[240];
				uint32_t n = 0;
				for (uint32_t r = 0; r < 2; r++) {
					const uint8_t *l = pl[i] + (uint64_t)r * sw;
					for (uint32_t x = 0; x <= 160; x += 16) {
						n += (uint32_t)snprintf(line + n, sizeof(line) - n, " %02x%02x", l[x], l[x + 1]);
					}
					n += (uint32_t)snprintf(line + n, sizeof(line) - n, " |");
				}
				LOG("LVT6 %ux%u %s rows:%s", sw, sh, nm[i], line);
			}
		}
	}
	for (int k = 0; !direct && k < (s_job.va2 != NULL ? 2 : 1); k++) {
''')
open(p, 'w', newline='\n').write(s)
