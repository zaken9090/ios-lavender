"""lavender: boot-arg lv_sklog=1 sends Skywalk's log lines (SK_ERR always, SK_D/SK_DF by sk_verbose) to printf, so
they reach the USB log; default 0: kprintf (serial only), as before.

usage: python mk_sklog.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def ed(path, pairs):
    p = f'{tree}/{path}'
    s = open(p, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:60], s.count(old))
        s = s.replace(old, new)
    open(p, 'w', newline='\n').write(s)


ed('bsd/skywalk/os_skywalk_private.h', [(
    '''#define _SK_D(_flag, _fmt, ...) do {                                    \\
''', '''extern int lv_sklog;    /* lavender: boot-arg lv_sklog=1: the lines go to printf (the USB log) */
#define _SK_D(_flag, _fmt, ...) do {                                    \\
'''), (
    '''	        kprintf("SK[%u]: %-30s " _fmt "\\n",                     \\
''', '''	        if (lv_sklog)                                           \\
	                printf("SK[%u]: %-30s " _fmt "\\n",              \\
	                    cpu_number(), __FUNCTION__, ##__VA_ARGS__); \\
	        else                                                    \\
	        kprintf("SK[%u]: %-30s " _fmt "\\n",                     \\
''')])

ed('bsd/skywalk/core/skywalk.c', [(
    '''uint64_t sk_verbose;
''', '''uint64_t sk_verbose;
int lv_sklog;
'''), (
    '''	PE_parse_boot_argn("sk_verbose", &sk_verbose, sizeof(sk_verbose));
''', '''	PE_parse_boot_argn("sk_verbose", &sk_verbose, sizeof(sk_verbose));
	PE_parse_boot_argn("lv_sklog", &lv_sklog, sizeof(lv_sklog));
''')])
print('ok')
