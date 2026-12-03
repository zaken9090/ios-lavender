"""lavender: USB command "lv:hold KEY MS" - a key held for MS milliseconds (KEY: power, volup, voldown, home;
50-5000 ms). A long press of the side button is how Siri is called; lv:power is a 120 ms press.

usage: python mk_keyhold.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/bsd/dev/sweet_usb.c'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''	ud_sleep_ms(120);
	sweet_hid_key(key, 0);
}
''', '''	ud_sleep_ms(120);
	sweet_hid_key(key, 0);
}

/* lv:hold KEY MS: that key held for MS milliseconds (50-5000) */
static void
ud_hold(const char *arg)
{
	static const char *const names[] = { "power", "volup", "voldown", "home" };
	int key = -1;
	unsigned ms = 0;

	for (int i = 0; i < 4; i++) {
		size_t n = strlen(names[i]);
		if (strncmp(arg, names[i], n) == 0 && arg[n] == ' ') {
			key = i;
			arg += n + 1;
			break;
		}
	}
	while (*arg >= '0' && *arg <= '9' && ms < 100000) {
		ms = ms * 10 + (unsigned)(*arg++ - '0');
	}
	if (key < 0 || ms < 50 || ms > 5000) {
		printf("LV USB: lv:hold power|volup|voldown|home MS (50-5000)\\n");
		return;
	}
	printf("LV USB: key %d held for %u ms by the host\\n", key, ms);
	sweet_hid_key(key, 1);
	ud_sleep_ms(ms);
	sweet_hid_key(key, 0);
}
''')
sub('''	} else if (strcmp(cmd, "lv:power") == 0) {
		ud_press(0);''', '''	} else if (strncmp(cmd, "lv:hold ", 8) == 0) {
		ud_hold(cmd + 8);
	} else if (strcmp(cmd, "lv:power") == 0) {
		ud_press(0);''')
open(p, 'w', newline='\n').write(s)
print('ok')
