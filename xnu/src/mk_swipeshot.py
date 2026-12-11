"""lavender: lv:swipe X1 Y1 X2 Y2 MS HOLD SHOT - a screenshot while the finger is still down (patch 1375).

lv:shot only runs after a command ends, so a swipe's middle (the home screen shrinking into the app
switcher, a page half dragged) could not be seen. With SHOT (1..HOLD ms, optional) the screenshot is
asked for that long into the hold: the presenter keeps the frame on the panel from then on (as lv:shot
does, mk_shotfreeze.py) and it goes out when the swipe's command has ended.

usage: python mk_swipeshot.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/sweet_usb.c'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	int v[6] = {0, 0, 0, 0, 0, 0};
	int need = swipe ? 5 : 2;
	int got = ud_numbers(arg, v, swipe ? 6 : 2);      /* lavender: an optional HOLD (xnu/src/mk_swipehold.py) */''',
    '''	int v[7] = {0, 0, 0, 0, 0, 0, 0};
	int need = swipe ? 5 : 2;
	int got = ud_numbers(arg, v, swipe ? 7 : 2);      /* lavender: an optional HOLD (xnu/src/mk_swipehold.py) */''')
sub('''		for (int held = 0; got >= 6 && held < v[5] && held < 3000; held += 8) {
			ud_sleep_ms(8);
			sweet_hid_touch(9, 1, v[2], v[3]);
		}''', '''		for (int held = 0; got >= 6 && held < v[5] && held < 3000; held += 8) {
			ud_sleep_ms(8);
			sweet_hid_touch(9, 1, v[2], v[3]);
			/* lavender (mk_swipeshot.py): SHOT ms into the hold the frame on the panel is kept for a screenshot */
			if (got >= 7 && v[6] > 0 && held < v[6] && held + 8 >= v[6]) {
				ud.shot_pending = true;
				sweet_shot_busy = 1;
				printf("LV USB: lv:swipe: screenshot %d ms into the hold\\n", v[6]);
			}
		}''')
open(path, 'w', newline='\n').write(s)
print('ok')
