"""lavender: Apple80211 country code and PHY mode (patch 1301).

Seen in wifid's own log (run wf5, OS_ACTIVITY_DT_MODE): it works out the country from the APs' 802.11d elements
and sets it (COUNTRY_CODE, 51); we refused, so it logged "Error setting locale -3903" and tried again every second,
later every 30 s, for as long as it ran. WiFiUsageInterfaceCapabilities maxInterfacePHYRate failed the same way
(-3903) on PHY_MODE (14).

Now:
- COUNTRY_CODE set keeps the code (the firmware keeps its own regulatory setting; nothing is sent to it) and posts
  COUNTRY_CODE_CHANGED (11); get gives it back (empty until set). A get of 3 bytes gets the letters alone, a longer
  one the struct (version, 3 letters).
- PHY_MODE get: supported 11a/b/g/n; active 11n when the join is HT (xnu 1300 sets lv_wlan_joined_ht), else 11g/11a.

usage: python mk_wlancc.py XNU_TREE   (after mk_wlanht.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


T = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
A = f'{tree}/bsd/dev/redwood_apple80211.c'

patch(T, '''static bool w_ht_check(void);                /* lavender (mk_wlanht.py) */
static bool s_ht, s_wmm;''', '''static bool w_ht_check(void);                /* lavender (mk_wlanht.py) */
static bool s_ht, s_wmm;
extern "C" { int lv_wlan_joined_ht; }        /* the join is HT (for Apple80211 PHY_MODE, mk_wlancc.py) */''')
patch(T, '''	LOG("t=%u ms: join: ht %u wmm %u mcs %u caps 0x%x ampdu %u/%u us", g_ms, ht != NULL, s_wmm, nmcs, htcaps, maxmpdu,
	    density);''', '''	LOG("t=%u ms: join: ht %u wmm %u mcs %u caps 0x%x ampdu %u/%u us", g_ms, ht != NULL, s_wmm, nmcs, htcaps, maxmpdu,
	    density);
	lv_wlan_joined_ht = ht != NULL;''')

patch(A, '''static unsigned result_next;                    /* which of what the last scan heard a SCAN_RESULT request gets next */''',
      '''static unsigned result_next;                    /* which of what the last scan heard a SCAN_RESULT request gets next */
static char country[3];                         /* what wifid set as the country (mk_wlancc.py) */
extern int lv_wlan_joined_ht;                   /* (TopazModem.cpp, mk_wlancc.py) */
static void post(uint32_t code, const void *data, uint32_t length);''')

# get: country code (no join needed)
patch(A, '''	case 21:                                /* how the last join went (0: not over yet) */
		lck_mtx_lock(&apple80211_lock);''', '''	case 51: {                              /* the country, as set (mk_wlancc.py) */
		struct {
			uint32_t version;
			char code[3], unused;
		} answer = { .version = 1 };

		lck_mtx_lock(&apple80211_lock);
		memcpy(answer.code, country, sizeof(country));
		lck_mtx_unlock(&apple80211_lock);
		return request->req_len < sizeof(answer) - 1 ? give(request, answer.code, sizeof(answer.code)) :
		       give(request, &answer, sizeof(answer));
	}
	case 14: {                              /* PHY mode: supported 11a/b/g/n; active 11n on an HT join (mk_wlancc.py) */
		struct redwood_sta_state *joined = kalloc_data(sizeof(*joined), Z_WAITOK | Z_ZERO);
		struct {
			uint32_t version, supported, active;
		} answer = { .version = 1, .supported = 0x2 | 0x4 | 0x8 | 0x10 };

		if (joined == NULL) {
			return ENOMEM;
		}
		redwood_sta_state(joined);
		if (joined->phase == REDWOOD_STA_JOINED) {
			answer.active = lv_wlan_joined_ht ? 0x10 : joined->bss.frequency < 4000 ? 0x8 : 0x2;
		}
		kfree_data(joined, sizeof(*joined));
		return give(request, &answer, sizeof(answer));
	}
	case 21:                                /* how the last join went (0: not over yet) */
		lck_mtx_lock(&apple80211_lock);''')

# set: country code
patch(A, '''	case 10:
		return set_scan(request, said, said_size);
	default:
		return EOPNOTSUPP;''', '''	case 10:
		return set_scan(request, said, said_size);
	case 51: {                              /* the country (mk_wlancc.py): kept, the firmware keeps its own */
		uint8_t asked[8] = {};
		size_t n = request->req_len < sizeof(asked) ? request->req_len : sizeof(asked);
		const uint8_t *code = n >= 7 ? asked + 4 : asked;
		int error;

		if (n < 2 || (error = copyin(request->req_data, asked, n)) != 0) {
			return n < 2 ? EINVAL : error;
		}
		lck_mtx_lock(&apple80211_lock);
		bool changed = memcmp(country, code, sizeof(country)) != 0;
		memcpy(country, code, sizeof(country));
		lck_mtx_unlock(&apple80211_lock);
		snprintf(said, said_size, " (country %c%c)", code[0] >= 0x20 ? code[0] : '?', code[1] >= 0x20 ? code[1] : '?');
		if (changed) {
			post(11, NULL, 0);              /* APPLE80211_M_COUNTRY_CODE_CHANGED */
		}
		return 0;
	}
	default:
		return EOPNOTSUPP;''')
print('ok')
