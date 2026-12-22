"""lavender: the scaler's ring does not write over a preview picture that waits for its turn on the panel (patch 1589).

The camera's preview goes through a ring of 8-bit pictures: the scaler writes the next one, CoreAnimation shows it
some frames later (its image queue holds 2-4 pictures at 60 frames a second: 40 ms on average from the write to the
swap, 59 at most measured). The ring had five pictures and skipped only those the display held at that moment
(pending, shown, just replaced). Each skipped one shortened the cycle, so with three held the scaler took a picture
written two or three frames ago that was still waiting in the queue: the panel then showed a newer moment in an
older picture's place, or a picture half written. Slo-mo's picture trembled on every movement although its frames
reached the panel evenly.

Now a picture is kept from its write until its swap came (200 ms at most) and for 40 ms after the swap (until the
display holds it); the ring grows up to twelve pictures when none is free, and an existing free one is taken before
a new one is made (a picture is busy for 6-7 frames at 60 a second: 2-4 waiting, 3 with the display; with eight
1-2 % were still written over). With no pool room for another picture the one that has waited longest is taken.
lv_m2s_await=0: as before.
A new picture starts black, not with what the pool memory held. Counted and logged: pictures written over while they
waited, packed pictures the display showed as themselves. lv_m2s_first_ms=N (a tool, default 0): the first picture
after a pause of the preview stays on the panel for N ms, to be looked at in a screenshot.

usage: python mk_ringwait.py XNU_TREE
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


patch('iokit/Kernel/arm/LavenderM2Scaler.cpp', [
    ('''#define M2S_RING 5                      /* (mk_m2sring.py) */
static SweetSurface *s_ring[M2S_RING];
static uint32_t s_ring_next;
''', '''#define M2S_RING 12                     /* (mk_m2sring.py; mk_ringwait.py: five, up to twelve when none is free) */
static SweetSurface *s_ring[M2S_RING];
static uint32_t s_ring_next;
/* lavender (mk_ringwait.py): 1 written, its swap has not come; 2 swapped, the display takes it; when that was */
static volatile uint8_t s_ring_await[M2S_RING];
static uint64_t s_ring_when[M2S_RING];
static uint32_t s_ring_picks, s_ring_over, s_ring_busy_shown;
static SweetSurface *volatile s_ring_busy;      /* the picture a transfer writes now */

static bool
m2s_ring_waits(int i, uint64_t now)
{
	uint64_t a = 0, b = 0;
	nanoseconds_to_absolutetime(200ull * NSEC_PER_MSEC, &a);
	nanoseconds_to_absolutetime(40ull * NSEC_PER_MSEC, &b);
	return (s_ring_await[i] == 1 && now - s_ring_when[i] < a) || (s_ring_await[i] == 2 && now - s_ring_when[i] < b);
}

/* the display's swap brought this picture */
extern "C" void lv_m2s_swapped(SweetSurface *s);
void
lv_m2s_swapped(SweetSurface *s)
{
	for (int i = 0; i < M2S_RING; i++) {
		if (s_ring[i] == s && s != NULL) {
			if (s_ring_busy == s) {
				s_ring_busy_shown++;
			}
			if (s_ring_await[i] == 1) {
				s_ring_when[i] = mach_absolute_time();
				s_ring_await[i] = 2;
			}
		}
	}
}
'''),
    ('''	uint32_t i = s_ring_next++ % M2S_RING;
	for (int n = 1; n < M2S_RING && s_ring[i] != NULL && lv_fb_holds(s_ring[i]) != 0; n++) {      /* (mk_m2sring.py) */
		i = s_ring_next++ % M2S_RING;
	}
	SweetSurface *t = s_ring[i];
''', '''	/*
	 * lavender (mk_ringwait.py): the next picture that the display does not hold and that does not wait for its swap;
	 * none: an empty place (up to eight pictures), or the one that has waited longest
	 */
	static int await = -1;
	if (await < 0) {
		await = 1;
		PE_parse_boot_argn("lv_m2s_await", &await, sizeof(await));
	}
	const uint64_t now = mach_absolute_time();
	int pick = -1, empty = -1, waits = -1, have = 0;
	uint32_t i = 0;
	for (int n = 0; n < M2S_RING; n++) {
		have += s_ring[n] != NULL;
	}
	for (int n = 0; n < M2S_RING && pick < 0; n++) {
		i = s_ring_next++ % M2S_RING;
		if (s_ring[i] == NULL) {
			if (await == 0) {
				pick = (int)i;          /* (as before: the ring's places in turn) */
			}
			empty = empty < 0 ? (int)i : empty;
		} else if (lv_fb_holds(s_ring[i]) != 0) {
			continue;
		} else if (await != 0 && m2s_ring_waits((int)i, now)) {
			waits = waits < 0 || s_ring_when[i] < s_ring_when[waits] ? (int)i : waits;
		} else {
			pick = (int)i;
		}
	}
	if (pick < 0 && empty >= 0 && (have < 5 || waits >= 0 || await == 0)) {
		pick = empty;                   /* (five first; more only when the others wait) */
	}
	if (pick < 0) {
		pick = waits >= 0 ? waits : (int)i;
	}
	i = (uint32_t)pick;
	s_ring_picks++;
	if (s_ring[i] != NULL && m2s_ring_waits((int)i, now)) {
		s_ring_over++;
	}
	if (s_ring_picks % 1800 == 0 && (s_ring_over | s_ring_busy_shown) != 0) {
		IOLog("LV M2S: ring: of 1800 pictures %u written over one that waited for its swap, %u swapped while written (%d in "
		    "the ring)\\n", s_ring_over, s_ring_busy_shown, have);
		s_ring_over = s_ring_busy_shown = 0;
	}
	SweetSurface *t = s_ring[i];
'''),
    ('''		if (pa == 0) {
			static uint32_t told;
			if (told++ < 4) {
				IOLog("LV M2S: no GPU pool room for a %ux%u picture\\n", w, h);
			}
			return NULL;
		}
''', '''		if (pa == 0 && waits >= 0 && s_ring[waits] != NULL && s_ring[waits]->width == w && s_ring[waits]->height == h &&
		    s_ring[waits]->pixelFormat == fmt) {
			i = (uint32_t)waits;            /* (mk_ringwait.py) no room to grow: the one that waited longest */
			t = s_ring[i];
			s_ring_over++;
		} else
		if (pa == 0) {
			static uint32_t told;
			if (told++ < 4) {
				IOLog("LV M2S: no GPU pool room for a %ux%u picture\\n", w, h);
			}
			return NULL;
		}
		if (t == NULL) {
'''),
    ('''		t->gpuPool = true;
		t->scanoutPhys = pa;
		t->poolSize = size;
		s_ring[i] = t;
''', '''		t->gpuPool = true;
		t->scanoutPhys = pa;
		t->poolSize = size;
		s_ring[i] = t;
		/* (mk_ringwait.py) black until it is written, not what the pool memory held */
		memset(va, fmt == 0x34323066u ? 0 : 16, (size_t)bpr * h);
		memset((uint8_t *)va + (size_t)bpr * h, 128, (size_t)bpr * h / 2);
'''),
    ('''			    a->width, a->height, a->bytesPerRow, a->offset, b->width, b->height, b->bytesPerRow, b->offset, p->allocSize);
		}
	}
''', '''			    a->width, a->height, a->bytesPerRow, a->offset, b->width, b->height, b->bytesPerRow, b->offset, p->allocSize);
		}
		}
	}
	s_ring_when[i] = now;                   /* (mk_ringwait.py) */
	s_ring_await[i] = 1;
	s_ring_busy = t;
	{
		/* lv_m2s_first_ms: the first picture after a pause stays the one shown, for that long (a tool) */
		static uint32_t first_ms = ~0u, first_id;
		static uint64_t first_at, last_at;
		if (first_ms == ~0u) {
			first_ms = 0;
			PE_parse_boot_argn("lv_m2s_first_ms", &first_ms, sizeof(first_ms));
		}
		if (first_ms != 0) {
			uint64_t gap = 0, win = 0;
			nanoseconds_to_absolutetime(300ull * NSEC_PER_MSEC, &gap);
			nanoseconds_to_absolutetime((uint64_t)first_ms * NSEC_PER_MSEC, &win);
			if (now - last_at > gap) {
				first_id = t->id;
				first_at = now;
				IOLog("LV M2S: first picture %u of a preview (%ux%u), held %u ms\\n", t->id, w, h, first_ms);
			}
			last_at = now;
			if (now - first_at < win && first_id != t->id) {
				t->retain();
				sweet_surface_tags(t, p);
				sweet_surface_709(t);
				p->showID = first_id;
				return t;
			}
		}
	}
'''),
    ('''		path = plain ? (s.va == cva ? "moved, pool view" : "moved") : (s.va == cva ? "filtered, pool view" : "filtered");
''', '''		path = plain ? (s.va == cva ? "moved, pool view" : "moved") : (s.va == cva ? "filtered, pool view" : "filtered");
		if (pk != NULL && s_ring_busy == d.s) {
			s_ring_busy = NULL;             /* (mk_ringwait.py) written */
		}
'''),
])

patch('iokit/Kernel/arm/SweetFramebuffer.cpp', [
    ('''extern "C" int lv_fb_holds(SweetSurface *s);    /* lavender (mk_m2sshown.py) */
''', '''extern "C" int lv_fb_holds(SweetSurface *s);    /* lavender (mk_m2sshown.py) */
extern "C" void lv_m2s_swapped(SweetSurface *s);        /* LavenderM2Scaler.cpp (mk_ringwait.py) */
'''),
    ('''				memcpy(&shownRec[0x54 + 4 * i], &other, sizeof(other));
				changed = true;
''', '''				memcpy(&shownRec[0x54 + 4 * i], &other, sizeof(other));
				changed = true;
				lv_m2s_swapped(z);              /* (mk_ringwait.py) the ring's picture has its swap */
'''),
    ('''			if (z != NULL) {
				z->release();
			}
			if (s != NULL) {
				s->release();
			}
		}
		if (changed) {
			rec = shownRec;
		}
''', '''			if (z != NULL) {
				z->release();
			} else if (s != NULL && (s->pixelFormat == 0x70343230u || s->pixelFormat == 0x70663230u)) {
				/* (mk_ringwait.py) a packed camera surface without its 8-bit picture: counted */
				static uint32_t self, said;
				self++;
				if (self - said >= 30 || said == 0) {
					IOLog("SWEET FB: %u packed camera pictures shown as themselves (surface %u names %u)\\n", self, sid, other);
					said = self;
				}
			}
			if (s != NULL) {
				s->release();
			}
		}
		if (changed) {
			rec = shownRec;
		}
'''),
])
print('ok')
