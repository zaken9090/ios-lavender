"""lavender: lv:vmmap NAME lists a process's IOKit mappings (patch 1502, diagnostics).

mediaserverd keeps 43 MB of IOKit mappings after the camera is closed (SML line, run mk1217b), its footprint 90 MB against
the 75 MB jetsam limit. lv:vmmap NAME prints every map entry counted as an IOKit mapping (iokit_acct): address, size,
VM tag, the object and whether its pages are the pool's (not managed by the VM), and a sum.

usage: python mk_lvvmmap.py XNU_TREE
"""
import sys

T = sys.argv[1]


def edit(p, pairs):
    s = open(T + p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, s.count(a), a[:70])
        s = s.replace(a, b)
    open(T + p, 'w', newline='').write(s)


edit('/osfmk/vm/vm_map.c', [
    ('''void
vm_map_iokit_mapped_region(vm_map_t map, vm_size_t bytes)
{''', '''/* lavender (mk_lvvmmap.py): the map's IOKit mappings (lv:vmmap) */
void lv_vmmap_iokit(vm_map_t map, const char *name);
void
lv_vmmap_iokit(vm_map_t map, const char *name)
{
	vm_map_entry_t e;
	uint64_t sum = 0, n = 0, small = 0, nsmall = 0;
	vm_map_lock_read(map);
	for (e = vm_map_first_entry(map); e != vm_map_to_entry(map); e = e->vme_next) {
		if (!e->iokit_acct || e->is_sub_map) {
			continue;
		}
		const vm_object_t o = VME_OBJECT(e);
		const uint64_t sz = e->vme_end - e->vme_start;
		sum += sz;
		n++;
		/* small ones counted by size; from 256 KB each on a line with its first page's physical address */
		if (sz < 256 * 1024) {
			small += sz;
			nsmall++;
			continue;
		}
		const ppnum_t pn = pmap_find_phys(map->pmap, e->vme_start);
		printf("LV VMMAP %s: 0x%llx %llu KB tag %u object %p size %llu KB resident %u pa 0x%llx%s%s\\n", name,
		    (uint64_t)e->vme_start, sz >> 10, VME_ALIAS(e), o, o ? (uint64_t)o->vo_size >> 10 : 0,
		    o ? o->resident_page_count : 0, (uint64_t)ptoa(pn), o && o->phys_contiguous ? " contiguous" : "",
		    o && o->private ? " private" : "");
	}
	vm_map_unlock_read(map);
	printf("LV VMMAP %s: %llu IOKit mappings, %llu KB (%llu under 256 KB: %llu KB)\\n", name, n, sum >> 10, nsmall, small >> 10);
}

void
vm_map_iokit_mapped_region(vm_map_t map, vm_size_t bytes)
{'''),
])
edit('/bsd/dev/sweet_usb.c', [
    ('''extern vm_offset_t ml_io_map(vm_offset_t, vm_size_t);
''', '''/* lavender (mk_lvvmmap.py): lv:vmmap NAME - the IOKit mappings of every process of that name */
extern void lv_vmmap_iokit(vm_map_t map, const char *name);
extern vm_map_t get_task_map(task_t);
static int
lv_vmmap_one(proc_t p, void *arg)
{
	const char *name = arg;
	char comm[MAXCOMLEN + 1];

	proc_name(proc_pid(p), comm, sizeof(comm));
	if (proc_pid(p) > 1 && strncmp(comm, name, MAXCOMLEN) == 0 && proc_task(p) != NULL) {
		lv_vmmap_iokit(get_task_map(proc_task(p)), comm);
	}
	return PROC_RETURNED;
}

extern vm_offset_t ml_io_map(vm_offset_t, vm_size_t);
'''),
    ('''	} else if (strncmp(cmd, "lv:hold ", 8) == 0) {''', '''	} else if (strncmp(cmd, "lv:vmmap ", 9) == 0 && cmd[9] != 0) {
		char name[MAXCOMLEN + 1];
		strlcpy(name, cmd + 9, sizeof(name));
		proc_iterate(PROC_ALLPROCLIST, lv_vmmap_one, name, NULL, NULL);    /* (mk_lvvmmap.py) */
	} else if (strncmp(cmd, "lv:hold ", 8) == 0) {'''),
])
print('mk_lvvmmap: ok')
