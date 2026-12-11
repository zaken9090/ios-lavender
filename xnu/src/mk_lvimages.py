"""lavender: lv:images NAME [TEXT] - the images dyld has loaded in a process (patch 1380, diagnostics).

Reads the process's dyld_all_image_infos (task all_image_info_addr) and prints "LV IMG NAME: N images" and
"LV IMG #i PATH" for every image whose path contains TEXT (all when TEXT is empty; at most 80 lines). Used to
see whether a framework was loaded in a daemon (CMCapture in mediaserverd) without touching the daemon.

usage: python mk_lvimages.py XNU_TREE   (after mk_lvwait.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


K = f'{tree}/osfmk/kern/kern_stackshot.c'
s = open(K, newline='').read()
s += '''
/* lavender (mk_lvimages.py): lv:images NAME [TEXT] - the images dyld lists in a process (diagnostics) */
void lv_images_dump(task_t task, int pid, const char *name, const char *text);

void
lv_images_dump(task_t task, int pid, const char *name, const char *text)
{
	uint64_t aii = task->all_image_info_addr;
	struct {
		uint32_t version, count;
		uint64_t array;
	} hdr = {};

	if (aii == 0 || vm_map_read_user(task->map, aii, &hdr, sizeof(hdr)) != KERN_SUCCESS) {
		printf("LV IMG %s pid %d: no image list\\n", name, pid);
		return;
	}
	printf("LV IMG %s pid %d: %u images (version %u)\\n", name, pid, hdr.count, hdr.version);
	unsigned shown = 0;
	for (uint32_t i = 0; i < hdr.count && i < 4096 && hdr.array != 0 && shown < 80; i++) {
		uint64_t ent[3];
		char path[160];
		if (vm_map_read_user(task->map, hdr.array + 24ULL * i, ent, sizeof(ent)) != KERN_SUCCESS) {
			break;
		}
		bzero(path, sizeof(path));
		if (ent[1] == 0 || vm_map_read_user(task->map, ent[1], path, sizeof(path) - 1) != KERN_SUCCESS) {
			continue;
		}
		if (text[0] != 0 && strnstr(path, text, sizeof(path)) == NULL) {
			continue;
		}
		shown++;
		printf("LV IMG #%u %s\\n", i, path);
	}
}
'''
open(K, 'w', newline='\n').write(s)

U = f'{tree}/bsd/dev/sweet_usb.c'
patch(U, '''/* lavender (mk_lvkill.py): lv:kill NAME - SIGKILL to every process of that name (diagnostics) */''',
      '''/* lavender (mk_lvimages.py): lv:images NAME [TEXT] - the images loaded in that process (diagnostics) */
extern void lv_images_dump(task_t task, int pid, const char *name, const char *text);
struct lv_images_arg {
	char name[MAXCOMLEN + 1];
	char text[48];
};

static int
lv_images_one(proc_t p, void *arg)
{
	struct lv_images_arg *a = arg;
	char comm[MAXCOMLEN + 1];

	proc_name(proc_pid(p), comm, sizeof(comm));
	if (proc_pid(p) > 0 && strncmp(comm, a->name, MAXCOMLEN) == 0 && proc_task(p) != NULL) {
		lv_images_dump(proc_task(p), proc_pid(p), a->name, a->text);
	}
	return PROC_RETURNED;
}

/* lavender (mk_lvkill.py): lv:kill NAME - SIGKILL to every process of that name (diagnostics) */''')
patch(U, '''	} else if (strncmp(cmd, "lv:kill ", 8) == 0 && cmd[8] != 0) {''', '''	} else if (strncmp(cmd, "lv:images ", 10) == 0 && cmd[10] != 0) {
		struct lv_images_arg a = {};
		const char *sp = strchr(cmd + 10, ' ');
		size_t nl = sp != NULL ? (size_t)(sp - (cmd + 10)) : strlen(cmd + 10);
		strlcpy(a.name, cmd + 10, MIN(nl + 1, sizeof(a.name)));
		if (sp != NULL) {
			strlcpy(a.text, sp + 1, sizeof(a.text));
		}
		proc_iterate(PROC_ALLPROCLIST, lv_images_one, &a, NULL, NULL);     /* (mk_lvimages.py) */
	} else if (strncmp(cmd, "lv:kill ", 8) == 0 && cmd[8] != 0) {''')
print('mk_lvimages: ok')
