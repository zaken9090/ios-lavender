"""lavender: the profiler's samples by thread (patch 1181, S5).

backboardd scrolling Settings is CPU-bound (CA's layer-tree update in QuartzCore, Mesa's state and draw
work) and runs on 1-1.5 cores; whether a late frame waits on CoreAnimation's render thread or on Mesa's
threaded-context driver thread decides what is worth making faster. The profiler (sweetprof=NAME) now
keeps each sample's thread and, after the image report, prints the 10 busiest threads:

  SPT NAME tid T n N user U kernel K name THREADNAME | IMAGE n IMAGE n IMAGE n

(user samples of that thread in its 3 busiest images). Always on with sweetprof (one more line block).

usage: python mk_profthreads.py XNU_TREE   (after mk_proffull.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


exc = f'{tree}/osfmk/kern/exception.c'
patch(exc, '''static uint64_t lvp_pc[LVP_N], lvp_lr[LVP_N];
''', '''static uint64_t lvp_pc[LVP_N], lvp_lr[LVP_N];
static uint64_t lvp_tid[LVP_N];                 /* lavender: each sample's thread (mk_profthreads.py) */
''')
patch(exc, '''	lvp_pc[i] = get_saved_state_pc(is);
	lvp_lr[i] = get_saved_state_lr(is);
}
''', '''	lvp_pc[i] = get_saved_state_pc(is);
	lvp_lr[i] = get_saved_state_lr(is);
	lvp_tid[i] = thread_tid(th);
}
''')
patch(exc, '''	lvp_by_image(name, map, n);
''', '''	lvp_by_image(name, map, n);
	{
		/* lavender (mk_profthreads.py): the busiest threads, and their busiest images */
		static uint64_t tids[32];
		static uint32_t tn[32], tu[32], timg[32][LVP_IMGS];
		static char tname[32][64];
		int nt = 0;
		bzero(tn, sizeof(tn));
		bzero(tu, sizeof(tu));
		bzero(timg, sizeof(timg));
		bzero(tname, sizeof(tname));
		for (uint32_t i = 0; i < n; i++) {
			int t = 0;
			while (t < nt && tids[t] != lvp_tid[i]) {
				t++;
			}
			if (t == nt) {
				if (nt == 32) {
					continue;
				}
				tids[nt++] = lvp_tid[i];
			}
			tn[t]++;
			if (lvp_user[i]) {
				tu[t]++;
				if (lvp_simg[i] < LVP_IMGS) {
					timg[t][lvp_simg[i]]++;
				}
			}
		}
		thread_t thread;
		task_lock(task);
		queue_iterate(&task->threads, thread, thread_t, task_threads) {
			uint64_t tid = thread_tid(thread);
			for (int t = 0; t < nt; t++) {
				if (tids[t] == tid) {
					thread_get_thread_name(thread, tname[t]);
				}
			}
		}
		task_unlock(task);
		for (int r = 0; r < 10 && r < nt; r++) {
			int b = -1;
			for (int t = 0; t < nt; t++) {
				if (tn[t] != 0 && (b < 0 || tn[t] > tn[b])) {
					b = t;
				}
			}
			if (b < 0) {
				break;
			}
			int top3[3] = { -1, -1, -1 };
			for (int k = 0; k < LVP_IMGS; k++) {
				for (int s = 0; s < 3; s++) {
					if (timg[b][k] != 0 && (top3[s] < 0 || timg[b][k] > timg[b][top3[s]])) {
						for (int z = 2; z > s; z--) {
							top3[z] = top3[z - 1];
						}
						top3[s] = k;
						break;
					}
				}
			}
			printf("SPT %s tid %llu n %u user %u kernel %u name %s | %s %u %s %u %s %u\\n", name, tids[b], tn[b], tu[b], tn[b] - tu[b],
			    tname[b][0] ? tname[b] : "-",
			    top3[0] >= 0 ? lvp_img[top3[0]].name : "-", top3[0] >= 0 ? timg[b][top3[0]] : 0,
			    top3[1] >= 0 ? lvp_img[top3[1]].name : "-", top3[1] >= 0 ? timg[b][top3[1]] : 0,
			    top3[2] >= 0 ? lvp_img[top3[2]].name : "-", top3[2] >= 0 ? timg[b][top3[2]] : 0);
			tn[b] = 0;
		}
	}
''')
print('ok')
