#!/usr/bin/env python3
"""Energy-model numbers from an lv:burn run (scratchpad burn.ps1 / xnu 1252).

Reads the LVM lines ("cpu a b c d | gold N MHz ... | bat V mV I mA ... | silver e f g h") and the "LV BURN cpu N:
... (R per us)" lines. Each second is classed by load: a burn window is a run of seconds with 1 or 4 cores of one
cluster near 100 %, an idle window a run with every core low. For each burn: the cluster, cores, Gold clock (from the
LVM line; Silver from the last "LV SILVER: L" line), work per core (iterations per us), battery current above the
idle seconds just before it (the LVM current is signed: negative = the battery is charging from USB; with the
charger at its input limit extra load shows 1:1 as less charge, so the difference is the load), and from those: mA per busy core and work per mA (energy efficiency).

usage: emodel.py LOG
"""
import re
import sys

LVM = re.compile(r"^LVM \d+ ms: cpu (\d+) (\d+) (\d+) (\d+) .*?gold (\d+) MHz.*?\| bat -?(\d+) mV (-?\d+) mA.*?silver (\d+) (\d+) (\d+) (\d+)")
BURN = re.compile(r"LV BURN cpu (\d+) \(on (\d+)\): (\d+) k iterations in (\d+) ms \((\d+) per us\)(?: \[\w+\] mode (\d+))?")
SILVER = re.compile(r"LV SILVER: L (\d+) -> (\d+)")


def main():
    text = open(sys.argv[1], "rb").read().decode("utf-8", "replace").splitlines()
    secs = []          # (gold loads, silver loads, gold MHz, mV, mA, silver MHz)
    burns = []         # (index of the second after which it printed, cpu, on, rate)
    silver_mhz = 1747
    for line in text:
        m = SILVER.search(line)
        if m:
            silver_mhz = round(int(m.group(2)) * 19.2)
        m = LVM.search(line)
        if m:
            g = [int(m.group(i)) for i in range(1, 5)]
            s = [int(m.group(i)) for i in range(8, 12)]
            secs.append((g, s, int(m.group(5)), int(m.group(6)), int(m.group(7)), silver_mhz))
            continue
        m = BURN.search(line)
        if m:
            burns.append((len(secs), int(m.group(1)), int(m.group(2)), int(m.group(5)), int(m.group(6) or 0)))

    def kind(sec):
        g, s = sec[0], sec[1]
        gb = sum(1 for x in g if x >= 90)
        sb = sum(1 for x in s if x >= 90)
        if gb == 0 and sb == 0 and max(g + s) < 40:
            return "idle"
        if gb in (1, 4) and sb == 0:
            return f"gold{gb}"
        if sb in (1, 4) and gb <= 1:
            return f"silver{sb}"
        return "mixed"

    # group burns that ended together
    groups = []
    for b in burns:
        if groups and b[0] - groups[-1][0][0] <= 1 and (b[1] >= 4) == (groups[-1][0][1] >= 4) and b[4] == groups[-1][0][4]:
            groups[-1].append(b)
        else:
            groups.append([b])
    print(f"{'mode':4} {'cluster':8} {'cores':5} {'MHz':5} {'work/core':9} {'idle mA':7} {'burn mA':7} {'mA/core':7} {'mW/core':7} {'work/mJ':7}")
    rows = []
    for grp in groups:
        end = grp[0][0]
        cluster = "silver" if grp[0][1] >= 4 else "gold"
        n = len(grp)
        want = f"{cluster}{n}"
        # the burn seconds: walk back from the end while the class is right
        i = end - 1
        while i >= 0 and kind(secs[i]) != want:
            i -= 1
        hi = i
        while i >= 0 and kind(secs[i]) == want:
            i -= 1
        lo = i + 1
        burn = secs[lo + 1:hi]            # drop the first and the last second
        j = lo - 1
        while j >= 0 and kind(secs[j]) != "idle":
            j -= 1
        idle = []
        while j >= 0 and kind(secs[j]) == "idle" and len(idle) < 6:
            idle.append(secs[j])
            j -= 1
        if len(burn) < 3 or len(idle) < 2:
            print(f"{grp[0][4]:4} {cluster:8} {n:5} (window not found: {len(burn)} burn s, {len(idle)} idle s)")
            continue
        med = lambda v: sorted(v)[len(v) // 2]
        ma_b = med([x[4] for x in burn])
        ma_i = med([x[4] for x in idle])
        mv = med([x[3] for x in burn])
        mhz = med([x[2] for x in burn]) if cluster == "gold" else burn[0][5]
        rate = sum(b[3] for b in grp) / n
        d = (ma_b - ma_i) / n
        mw = d * mv / 1000
        eff = rate * 1000 / mw if mw > 0 else 0       # iterations per us per W = M iterations per J ... per mJ: x1e-3
        rows.append((grp[0][4], cluster, n, mhz, rate, d, mw))
        print(f"{grp[0][4]:4} {cluster:8} {n:5} {mhz:5} {rate:9.0f} {ma_i:7} {ma_b:7} {d:7.0f} {mw:7.0f} {eff:7.0f}")
    return rows


if __name__ == "__main__":
    main()
