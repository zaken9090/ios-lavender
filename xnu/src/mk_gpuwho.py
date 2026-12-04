"""lavender: GPU submissions by process (patch 1256).

In the first two minutes after boot the home screen's animations run GPU-bound at ~36 fps (wf1): the GPU does
1.7-1.9x the work a frame (texture requests, ALU, RB passes) it does two minutes later (wf2), while backboardd's own
canvas is no bigger (5.7 against 8.1 Mpx a display frame). So somebody else feeds the GPU. Every client (backboardd's
GL through freedreno, the LVMetal clients) submits through RedwoodGPUUserClient::submit; count submissions and
command words per process and print the biggest every five seconds with the other RedwoodGPU lines:
  "RedwoodGPU who: NAME S/W, ..." (S submissions, W thousand command words, most words first, up to 8).

usage: python mk_gpuwho.py XNU_TREE   (after mk_energy.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


G = f'{tree}/iokit/Kernel/arm/RedwoodGPU.cpp'
patch(G, '''} gGPUStat;
''', '''} gGPUStat;

/* lavender (mk_gpuwho.py): submissions and command words by process, under gGPULock */
#define LV_WHO 16
static struct {
	char name[20];
	uint32_t subs;
	uint64_t words;
} lv_who[LV_WHO];

static void
lv_who_add(uint32_t words)
{
	char name[20];
	unsigned i;

	proc_selfname(name, sizeof(name));
	for (i = 0; i < LV_WHO && lv_who[i].subs != 0; i++) {
		if (strncmp(lv_who[i].name, name, sizeof(name)) == 0) {
			break;
		}
	}
	if (i == LV_WHO) {
		i = LV_WHO - 1;                 /* full: the last slot takes the rest */
		strlcpy(lv_who[i].name, "(other)", sizeof(lv_who[i].name));
	} else if (lv_who[i].subs == 0) {
		strlcpy(lv_who[i].name, name, sizeof(lv_who[i].name));
	}
	lv_who[i].subs++;
	lv_who[i].words += words;
}

static void
lv_who_say(void)
{
	char line[400];
	size_t at = 0;
	bool used[LV_WHO] = { false };

	for (int k = 0; k < 8; k++) {
		int best = -1;
		for (int i = 0; i < LV_WHO; i++) {
			if (lv_who[i].subs != 0 && !used[i] && (best < 0 || lv_who[i].words > lv_who[best].words)) {
				best = i;
			}
		}
		if (best < 0) {
			break;
		}
		used[best] = true;
		int n = snprintf(line + at, sizeof(line) - at, "%s%s %u/%llu", k ? ", " : "", lv_who[best].name, lv_who[best].subs,
		    lv_who[best].words / 1000);
		if (n < 0 || (size_t)n >= sizeof(line) - at) {
			break;
		}
		at += (size_t)n;
	}
	IOLog("RedwoodGPU who: %s\\n", line);
	bzero(lv_who, sizeof(lv_who));
}
''')
patch(G, '''	gGPUStat.submissions++;
	gGPUStat.commands += count;
''', '''	gGPUStat.submissions++;
	gGPUStat.commands += count;
	{
		uint32_t all = 0;               /* (mk_gpuwho.py) */
		for (uint32_t i = 0; i < count; i++) {
			all += words[i];
		}
		lv_who_add(all);
	}
''')
patch(G, '''		bzero(&gGPUStat, sizeof(gGPUStat));
''', '''		bzero(&gGPUStat, sizeof(gGPUStat));
		lv_who_say();                   /* (mk_gpuwho.py) */
''')
print('ok')
