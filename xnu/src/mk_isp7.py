r"""lavender: the flashlight's level changes while it is lit (patch 1390).

lv_torch_cmd() answered every command while the LEDs were lit with "already lit", so dragging the Control
Centre slider changed nothing until the flashlight was turned off and on. Now a command while the torch is
lit until off (ms 0) sets the new current: the torch thread writes both LEDs' target current within 50 ms.

usage: python mk_isp7.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, subs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (rel, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch('bsd/dev/sweet_torch.c', [
    (r'''static uint32_t torch_ma, torch_ms;
''', r'''static uint32_t torch_ma, torch_ms;
static volatile uint32_t torch_new_ma;  /* lavender (mk_isp7.py): a new current while lit until off */
'''),
    (r'''	for (uint32_t t = 0; t < ms && !torch_stop; t += 50) {          /* (lv:torch 0 ends it within 50 ms) */''',
     '''	for (uint32_t t = 0; t < ms && !torch_stop && torch_new_ma == 0; t += 50) {    /* (lv:torch 0 ends it within 50 ms) */'''),
    (r'''		torch_sleep_ms(torch_ms == 0 || torch_ms - t >= 250 ? 250 : torch_ms - t);
''', r'''		torch_sleep_ms(torch_ms == 0 || torch_ms - t >= 250 ? 250 : torch_ms - t);
		if (torch_new_ma != 0) {
			/* (mk_isp7.py) the flashlight's new level */
			uint32_t ma = torch_new_ma;

			torch_new_ma = 0;
			if (ma != torch_ma) {
				torch_ma = ma;
				v = (uint8_t)(torch_ma / 5 - 1);
				for (unsigned ch = 0; ch < 2; ch++) {
					bad |= treg(1, 0x43 + ch, &v);
				}
				printf("LV TORCH: now %u mA a LED (writes %s)\n", torch_ma, bad ? "FAILED" : "ok");
			}
		}
'''),
    (r'''	if (!OSCompareAndSwap(0, 1, &torch_busy)) {
		printf("LV TORCH: already lit\n");''', r'''	if (!OSCompareAndSwap(0, 1, &torch_busy)) {
		if (torch_ms == 0 && n[1] == 0 && !torch_stop) {
			torch_new_ma = n[0] < 5 ? 5 : n[0] > TORCH_MAX_MA ? TORCH_MAX_MA : n[0];      /* (mk_isp7.py) */
			return;
		}
		printf("LV TORCH: already lit\n");'''),
])
print('mk_isp7: ok')
