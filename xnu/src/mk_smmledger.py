"""lavender: the memory sampler names what a footprint is made of (patch 1500).

mediaserverd is killed by jetsam after every camera use (footprint 77-98 MB against its inactive limit of 75 MB) and the
SMM line said only "foot". An SML line after it now gives the task's ledger entries that make up phys_footprint (MB):
internal, internal compressed, IOKit mappings, alternate accounting (+ compressed), page tables, purgeable
non-volatile (+ compressed), tagged, media, graphics, network.

usage: python mk_smmledger.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/osfmk/kern/exception.c'
s = open(p, newline='').read()
a = '''LV_MB(vm_page_free_target), LV_MB(vm_page_throttle_limit));

	task_lock(task);
	queue_iterate(&task->threads, thread, thread_t, task_threads) {'''
assert s.count(a) == 1
s = s.replace(a, '''LV_MB(vm_page_free_target), LV_MB(vm_page_throttle_limit));
	{
		/* lavender (mk_smmledger.py): what the footprint is made of */
		static const char *const nm[] = { "int", "intc", "iokit", "alt", "altc", "pt", "purgnv", "purgnvc", "tag", "tagc",
			                          "media", "mediac", "gfx", "gfxc", "net", "netc" };
		const int id[] = { task_ledgers.internal, task_ledgers.internal_compressed, task_ledgers.iokit_mapped,
			           task_ledgers.alternate_accounting, task_ledgers.alternate_accounting_compressed, task_ledgers.page_table,
			           task_ledgers.purgeable_nonvolatile, task_ledgers.purgeable_nonvolatile_compressed,
			           task_ledgers.tagged_footprint, task_ledgers.tagged_footprint_compressed, task_ledgers.media_footprint,
			           task_ledgers.media_footprint_compressed, task_ledgers.graphics_footprint,
			           task_ledgers.graphics_footprint_compressed, task_ledgers.network_nonvolatile,
			           task_ledgers.network_nonvolatile_compressed };
		char line[400];
		int n = snprintf(line, sizeof(line), "SML %s", name);
		for (unsigned i = 0; i < sizeof(id) / sizeof(id[0]) && n < (int)sizeof(line) - 24; i++) {
			ledger_amount_t b = 0;
			if (ledger_get_balance(task->ledger, id[i], &b) == KERN_SUCCESS) {
				n += snprintf(line + n, sizeof(line) - n, " %s %lld.%lld", nm[i], (long long)(b >> 20),
				    (long long)(((b & 0xfffff) * 10) >> 20));
			}
		}
		printf("%s\\n", line);
	}
	task_lock(task);
	queue_iterate(&task->threads, thread, thread_t, task_threads) {''')
a = '#include <kern/task.h>\n'
assert s.count(a) == 1
s = s.replace(a, a + '#include <kern/ledger.h>                /* lavender (mk_smmledger.py) */\n')
open(p, 'w', newline='').write(s)
print('mk_smmledger: ok')
