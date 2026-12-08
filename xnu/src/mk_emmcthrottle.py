"""lavender: the eMMC disk answers DKIOCGETTHROTTLEMASK and DKIOCISSOLIDSTATE (patch 1314).

xnu throttles low-priority (background, utility) I/O behind foreground I/O in spec_strategy:
throttle_info_update_internal counts I/O in flight per tier and throttle_lowpri_io puts
background threads to sleep while the UI's I/O runs. It tracks in-flight I/O only for a mount
whose disk gave a throttle mask (vfs_init_io_attributes: DKIOCGETTHROTTLEMASK), and picks the
SSD windows when the disk says it is solid state. The eMMC driver answered ENOTTY to both, so at
boot ~20 s of daemon reads (1.8 GB, the card 97 % busy) competed with SpringBoard, backboardd
and PosterBoard on equal terms; the lock screen's wallpaper came ~22-27 s after the first LVM line.

Now the disk gives throttle mask 1 (unit 0, the only disk) and says it is solid state.

boot-arg lv_emmc_throttle=0: both ioctls unanswered (as before).

usage: python mk_emmcthrottle.py XNU_TREE   (after mk_emmcadma.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/sweet_ufs.c'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (old, s.count(old))
    s = s.replace(old, new)


rep('''	case DKIOCGETMAXSEGMENTCOUNTREAD:
	case DKIOCGETMAXSEGMENTCOUNTWRITE:
		*o = 1;
		return 0;''', '''	case DKIOCGETMAXSEGMENTCOUNTREAD:
	case DKIOCGETMAXSEGMENTCOUNTWRITE:
		*o = 1;
		return 0;
	case DKIOCGETTHROTTLEMASK:              /* lavender (mk_emmcthrottle.py): I/O tiers tracked */
		if (!lv_emmc_throttle) {
			return ENOTTY;
		}
		*o = 1;
		return 0;
	case DKIOCISSOLIDSTATE:
		if (!lv_emmc_throttle) {
			return ENOTTY;
		}
		*f = 1;
		return 0;''')

rep('''static uint32_t lv_emmc_spin_us = 40, lv_emmc_nap_us = 100, lv_emmc_log;''',
    '''static uint32_t lv_emmc_spin_us = 40, lv_emmc_nap_us = 100, lv_emmc_log;
static uint32_t lv_emmc_throttle = 1;   /* lavender: mk_emmcthrottle.py */''')

rep('''	PE_parse_boot_argn("lv_emmc_log", &lv_emmc_log, sizeof(lv_emmc_log));''',
    '''	PE_parse_boot_argn("lv_emmc_log", &lv_emmc_log, sizeof(lv_emmc_log));
	PE_parse_boot_argn("lv_emmc_throttle", &lv_emmc_throttle, sizeof(lv_emmc_throttle));''')

open(path, 'w', newline='\n').write(s)
print('ok')
