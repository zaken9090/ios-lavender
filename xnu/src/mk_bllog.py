"""lavender: the brightness properties iOS sets, in full (patch 1320).

CoreBrightness sets "DisplayBrightness" (a dictionary) on the backlight service besides brightness-nits;
the log printed only "OSDictionary 0" and stopped after 24 lines, before the lock and wake transitions.
Now the entries of a dictionary are printed too (one level: numbers, booleans, strings), and the number of
lines is a boot-arg.

boot-args:
  lv_bllog=N   lines of "SWEET BL:" (default 24, as before)

usage: python mk_bllog.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (old, s.count(old))
    s = s.replace(old, new)


rep('''	static uint32_t logs;
	if (d == NULL || logs >= 24) {
		return;
	}
	OSCollectionIterator *it = OSCollectionIterator::withCollection(d);
	OSSymbol *k;
	while (it != NULL && (k = OSDynamicCast(OSSymbol, it->getNextObject())) != NULL) {
		OSObject *v = d->getObject(k);
		OSNumber *n = OSDynamicCast(OSNumber, v);
		if (logs++ < 24) {
			IOLog("SWEET BL: %s set %s = %s %llu\\n", who, k->getCStringNoCopy(),
			    v ? v->getMetaClass()->getClassName() : "null", n ? n->unsigned64BitValue() : 0);
		}
	}
	OSSafeReleaseNULL(it);''', '''	static uint32_t logs;
	static int cap = -1;                    /* lavender (mk_bllog.py): lv_bllog=N lines */
	if (cap < 0) {
		cap = 24;
		PE_parse_boot_argn("lv_bllog", &cap, sizeof(cap));
	}
	if (d == NULL || logs >= (uint32_t)cap) {
		return;
	}
	OSCollectionIterator *it = OSCollectionIterator::withCollection(d);
	OSSymbol *k;
	while (it != NULL && (k = OSDynamicCast(OSSymbol, it->getNextObject())) != NULL) {
		OSObject *v = d->getObject(k);
		OSNumber *n = OSDynamicCast(OSNumber, v);
		OSDictionary *sub = OSDynamicCast(OSDictionary, v);
		char more[256] = "";
		if (sub != NULL) {
			/* lavender (mk_bllog.py): the entries of a dictionary, one level */
			OSCollectionIterator *si = OSCollectionIterator::withCollection(sub);
			OSSymbol *sk;
			size_t o = 0;
			while (si != NULL && (sk = OSDynamicCast(OSSymbol, si->getNextObject())) != NULL && o + 48 < sizeof(more)) {
				OSObject *sv = sub->getObject(sk);
				OSNumber *sn = OSDynamicCast(OSNumber, sv);
				OSBoolean *sb = OSDynamicCast(OSBoolean, sv);
				OSString *ss = OSDynamicCast(OSString, sv);
				if (sn != NULL) {
					o += (size_t)snprintf(more + o, sizeof(more) - o, " %s=%llu", sk->getCStringNoCopy(), sn->unsigned64BitValue());
				} else if (sb != NULL) {
					o += (size_t)snprintf(more + o, sizeof(more) - o, " %s=%s", sk->getCStringNoCopy(), sb->isTrue() ? "yes" : "no");
				} else if (ss != NULL) {
					o += (size_t)snprintf(more + o, sizeof(more) - o, " %s=%s", sk->getCStringNoCopy(), ss->getCStringNoCopy());
				} else {
					o += (size_t)snprintf(more + o, sizeof(more) - o, " %s=(%s)", sk->getCStringNoCopy(),
					    sv ? sv->getMetaClass()->getClassName() : "null");
				}
			}
			OSSafeReleaseNULL(si);
		}
		if (logs++ < (uint32_t)cap) {
			IOLog("SWEET BL: %s set %s = %s %llu%s\\n", who, k->getCStringNoCopy(),
			    v ? v->getMetaClass()->getClassName() : "null", n ? n->unsigned64BitValue() : 0, more);
		}
	}
	OSSafeReleaseNULL(it);''')

open(path, 'w', newline='\n').write(s)
print('ok')
