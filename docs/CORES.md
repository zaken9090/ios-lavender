# Cores: what iOS does with efficiency cores, and what our Silver cores need (PLAN S1, 2026-11-28)

Sources: xnu-8796.141.3 (read by a subagent, paths below), the base's patches 0140-0142, the first
lavender project's patches 0993 / 0994 / 1003 / 1026 and its commit cbc75fa, our bench logs.

## 1. What iOS does (XNU, AMP phones)

- iOS 16 on P+E phones runs the plain "amp" scheduler (`sched_amp_dispatch`, osfmk/kern/sched_amp.c);
  Edge is macOS-only (osfmk/arm64/proc_reg.h:85-99). One P and one E cluster exactly
  (sched_amp_common.c:437). `__ARM_AMP__` comes from the CPU-family header, and is dropped when
  `MAX_CPU_CLUSTERS == 1` (board_config.h:120).
- The kernel learns the cluster from the device tree: `/cpus/*` `cluster-type` = 'E' (0x45) or 'P' (0x50)
  (`ml_parse_cpu_topology`, osfmk/arm64/machine_routines.c:944-1132); absent = one SMP cluster.
- Who runs where (`recommended_pset_type`, osfmk/kern/processor.c:1643), by base priority:
  1. a thread bound to a cluster: that cluster;
  2. background (base_pri <= 4) and utility (<= 20): **E**;
  3. everything else: what the thread group recommends (CLPC); with no recommendation, user threads
     (default, user-initiated, UI, fixed, realtime) go to **P** and all kernel_task threads to **E**.
- E work never runs on P while an E core is recommended. P work spills to E only when no P core is idle,
  the P load is at least ncpu + 3 (`sched_amp_spill_count`) and the thread is not realtime; only E cores
  steal (from the P queue); an idle P core pulls P threads back from E.
- CLPC (closed kext) adds: per-thread-group recommendations (so utility work of a foreground app may
  ride P, kernel threads are not all on E), recommended / powered cores, and all of DVFS. Open XNU has
  no frequency governor: only the callbacks (sched_perfcontrol_*: oncore / offcore / csw / state_update /
  max_runnable_latency, osfmk/arm/machine_routines.h:1084-1238).
- So on a real iPhone the daemons we see eating the Gold cores after boot (dasd, biomed, coreduetd,
  contextstored, duetexpertd, analyticsd, mobileassetd ... : background / utility QoS) run on E cores
  and never take a P core from backboardd, SpringBoard or the app.

## 2. What our Silver cores need

- The translation granule is a compile-time global (`__ARM_16K_PG__` -> ARM_PGSHIFT, TCR for every CPU;
  nothing reads ID_AA64MMFR0.TGran). Silver has no 16K granule (HARDWARE.md), so all eight cores means a
  **4K-granule kernel**. User space keeps 16K pages: without `__ARM_16K_PG__` the VM page size is a
  runtime constant set to 16K above 1 GB of RAM (osfmk/arm/arm_init.c:396-411, PAGE_RATIO 4), and
  64-bit tasks get 16K from the commpage / `vm_map_set_page_shift` (mach_loader.c:511).
- It exists already: the base builds with `TOPAZ_4K=1` (0140: 4 KiB pages, 0141: Gold = P, Silver = E,
  0142: early console). An earlier work ran it: 0993 / 0994 / 1003 (4K kernel booted on Gold, ADT
  `--all8`, shim `lv_gold=`) and 1026 (AMP made safe: no NULL ecore_set, kernel threads on P, boot-args
  lv_amp_spill / lv_amp_steal / lv_amp_spillsteal).
- Its result (commit cbc75fa, 2026-11-21): eight cores with sched_amp were **stable but ~9 % slower in
  Settings** than four Gold cores with Clutch (one render thread; and a four-core boot stalled on an AMP
  kernel), so AMP was switched off there. Without AMP eight cores were slower too (the render thread
  landed on a 1.37 GHz A53 as often as on an A73).
- Needed here: build our series (to 1171) with TOPAZ_4K, 4K-clean drivers (GPU, IOSurface, modem, Wi-Fi,
  audio were written on 16K), `MAX_CPUS 8`, `MAX_CPU_CLUSTERS 2`, `__ARM_AMP__`, ADT with eight cpu nodes
  and `cluster-type`, PSCI start of the Silver cores, Silver clock (PLL L 72 = 1382 MHz at entry; top
  1843 MHz) and its rail (PM660 S1).
- Risks: 4x smaller TLB reach on the Gold cores (CPU-bound backboardd would lose some), kernel threads
  confined to E without a controller (our display / GPU / touch threads must be bound to P), A73 / A53
  feature differences (commpage from the boot CPU), all drivers retested.

## 3. Would it buy smoothness? (measured before building anything)

Bench "Settings slow drag", kernel run-46125445657, GPU 300 MHz, tools/late.py:

| run | when | Gold | CPU load | late frames | seconds without a late frame |
|---|---|---|---|---|---|
| ar1 | right after boot | 1747 MHz | 309 % | 5.4 % | 6 % |
| ar2 | same boot, after 8 min idle (a ReportCrash ran) | 1747 MHz | 289 % | 8.3 % | 6 % |
| au2 | second bench of a boot | 1747 MHz | 220 % | 8.3 % | 0 % |
| as1 | right after boot | 2208 MHz | 330 % | 8.7 % | 6 % |
| as2 | second bench of a boot | 2208 MHz | 218 % | 4.1 % | 31 % |

With the background quiet (170-220 % of 400 % used: backboardd ~113 %, Preferences ~40 %, SpringBoard
~20 %) the late frames stay. **Cores are not what Settings lacks**; E cores would help the minutes after
boot and bursts (ReportCrash, daemons), not the steady dips. A faster Gold clock halves them (as2).
Per-frame lines (touch_lat=1, au2): a GL frame of backboardd takes 1.4 ms (median; p99 12.7 ms); 86 % of
the late frames begin late after a short frame - the delay is before drawing. Found there:
- every IOSurface an app makes asks for contiguous memory first and the request fails after two scans of
  all pages and a zone_gc (xnu 1172 backs off);
- the panel refreshes at ~61.5 Hz (SWEET INTF1: 308-314 frames per 300 ticks) while CoreAnimation gets a
  free-running ~59.3 Hz tick: about two repeated frames a second by construction. sweetfb_lock=1 (tick
  from the panel) gave 48-56 fps in Settings (at1 / at2): the budget becomes 16.26 ms. To do: the panel
  at 60.0 Hz (DSI timing) and then the tick from the panel.

## 4. S2 first run: eight cores on a 4 KiB kernel (2026-11-29)

- CI: `gh workflow run xnu -f topaz_4k=1` builds the whole series with TOPAZ_4K (base 0140-0142: 4 KiB
  granule, compact kernel VA, `__ARM_AMP__`, Gold = P, Silver = E, Edge scheduler).
- Needed on lavender: xnu 1200 (the base's 4K paths drew the early console at topaz's 0x5c000000, where
  lavender has no RAM: reset into MIUI before any output; lavender's splash 0x9d400000 shares its 1 GB slot
  with the RAM, so the blocks go into the V=P L2 table already there); xnu 1201 (diagnostic bands, to be
  removed); tools/adtcpus.py (cluster-type 'P' for Gold, Silver cpu nodes 'E' with the Gold node's
  compatible: SweetCPU matches 'qcom,kryo470'); the shim powers ABL's boot core (Silver MPIDR 0) off with
  PSCI CPU_OFF once Gold runs (CPU_ON 0x0 was -4 ALREADY_ON while it sat in WFI).
- Run k8c (kernel run-46252563875, ADT lavender-full-bt-4k8.adt, cpus=8): 8/8 CPUs alive, iOS fully up,
  load spills to the Silver cores (430-460 % in all). Bench (late.py, backboardd frames):

| kernel | home fps | settings fps | late frames | "start" late | render avg |
|---|---|---|---|---|---|
| 16K, 4 Gold (d98 / hz1) | ~25.4 | ~57-59 | 3.1 % / 2.6 % | 192 / 182 | 3.1 / 2.6 ms |
| 4K, 4 Gold (k4f) | 25.2 / 25.9 | 49.5 / 51.3 | 1.6 % | 103 | 3.4 ms |
| 4K, 8 cores (k8c) | 22.7 / 24.0 | 52.5 / 52.5 | 1.6 % | 75 | 4.0 ms |

- Read: about half the late frames of the 16K kernel (frames started late fall most); each frame takes
  longer (4 KiB pages: TLB reach; Silver at 1382 MHz). Next: Silver clock and rail (1843 MHz), keep the
  display / GPU / touch threads on P, then compare again (late %, settings fps).

### S2, second round (2026-11-29 afternoon): Silver clock and QoS placement

- xnu 1202: Silver at 1747.2 MHz (L 91). This chip's stock Silver voltages (open-loop fuses rows 65/67/71 by the
  sdm660 cprh-kbss layout + the DT fuse adjustment; the same reading reproduces the known Gold values):
  633.6 MHz 610 mV, 902.4 668, 1113.6 695, 1401.6 777, 1747.2 ~873 (interpolated), 1843.2 900 mV. 1747 MHz fits
  the 872 mV PM660 S1 already has; 1843 would need 900 mV + Silver array mux + mem-acc level 3 (not done).
  The Silver RCG (0x17911000) takes its PLL as source 5 (Gold's: 3); XO during the relock.
- xnu 1203: utility / background thread-group buckets prefer the E cluster (as CLPC recommends), lv_amp_ute,
  default 1 (with Silver at 1382 MHz, run k8d, it cost Settings fps; with 1747 MHz it pays).

| run | config | home fps | settings fps | late | started late |
|---|---|---|---|---|---|
| d98 / hz1 | 16K, 4 Gold | ~25 | ~57-59 | 3.1 / 2.6 % | 192 / 182 |
| k8e / k8eb | 4K, 8 cores, Silver 1747 | 24.1 / 25.9 | 53.2 / 48.3 | 1.5 / 1.8 % | 90 / 48 |
| k8f / k8fb | + UT/BG on E | 22.3 / 35.5 | 53.1 / 52.6 | 0.9 / 1.2 % | 25 / 19 |

- Tour (3 rounds, apps + switcher + App Library): k8t1 (4K, 8 cores, ute 1) 40979 frames, 1.26 % late, render
  avg 3.08 ms, 0 hangs, pool 81 MB; dm1 (16K, 4 Gold) 44272 frames, 1.22 % late, 2.75 ms. So: in the Settings
  drag bench late frames fall to a third; in the tour they are the same; the 4K kernel draws ~7-10 % fewer frames
  (4 KiB pages: TLB reach). 16K stays the default for now.

### S2, third round (2026-11-29 evening): series of three boots each

| series | kernel / config | home fps | settings fps | late | started late / 1000 | frames |
|---|---|---|---|---|---|---|
| A | 16K, 4 Gold | 25.3 | 58.0 | 1.95 % | 13.6 | 43561 |
| B | 4K, 8 cores, UT/BG on E, base Edge spill/steal | 22.3 | 51.7 | 1.05 % | 4.0 | 37686 |
| C | + 1205 (FIXPRI/FG/IN never go to E) | 24.9 | 54.2 | 1.50 % | 8.9 | 41448 |
| D | + DF kept on P too (lv_amp_uip=2) | 24.1 | 54.7 | 1.49 % | 8.3 | 38807 |
| E | uip 1, UT/BG not pushed to E (lv_amp_ute=0) | 24.4 | 55.2 | 1.53 % | 10.0 | 44906 |

- t4k / t16 (one boot each, same four Gold cores, xnu 1204 LVT line): the 4 KiB granule alone costs ~1-4 %
  (settings 58.7 vs 59.1, home 25.0 vs 26.1); L1 TLB refills 1.6 vs 1.2 per thousand cycles.
- Most of B's loss was interactive threads stolen / spilled onto Silver (1205 fixes it). What is left against
  A (~3 % home, ~5 % settings) is the granule plus the Silver cores' own memory traffic (E, with less work
  pushed to Silver, is the best of the 8-core rows). Audio, Bluetooth, modem, Wi-Fi come up as on 16K.

## 5. Default back to 16K on four Gold (2026-11-30)

After UBWC (userland freedreno-a5xx-ubwc.patch) and glmemo (patch_memo.py) the home screen is CPU-bound; the 4 KiB
granule then costs ~25 % (slow home 16K 4 Gold 44.5-45.2 fps; 4K 4 Gold 33.9; 4K 8 cores 32.7-34.1; Settings 60 in
all). The 16K kernel is the default again (CI topaz_4k=0, Gold-only ADTs, cpus=4); the 4K eight-core build stays
available (`gh workflow run xnu -f topaz_4k=1`, `tools/mkadt.py --all8`, shim/out/*-8c.adt, cpus=8). The Silver
cores return with the mixed-granule mode (docs/MIXED-GRANULE.md).

# 16-byte pairs are not one access here (2026-12-17, xnu 1483)

libobjc keeps a method cache entry {imp, sel} in 16 bytes: one stp writes it, one ldp in objc_msgSend reads it, no
barrier. Apple's cores make an aligned pair one access; Cortex-A73 and A53 promise that for each 8 bytes only (no
FEAT_LSE2). Another CPU can see the new sel with the old imp, 0, and as the imp is stored xored with the class,
objc_msgSend jumps to the class: pc = x16 = x17, x9 = x1. A scan of the logs (1807 with crash lines) found 71 such
crashes in 33 processes: SpringBoard 11, geod 10, donotdisturbd 5, liveactivitiesd 5, mediaserverd 2, ... - the random
"sig 10 code 2" of daemons, and some of the resprings.

mk_objctear.py puts it right in the kernel where the process would get its signal: the entry (x13 + 16, the ldp steps
back) is read again, whole by then, and the thread goes on at the right imp. Nothing on the normal path.
Seen on the phone in run pk12172: a process met such an entry and went on.
"LV OBJC: ... read half written" says it happened; lv_objctear=0: off. Other lock-free 16-byte pairs in iOS would have the
same weakness; none is known.

## Battery sag guard (xnu 1563, 2026-12-21)

Under the camera's ~1 A an almost empty cell (gauge 3-4 %) sagged to 2.45-2.5 V and the phone went silent (brownout). At 90 % the
same load stays at 3.95-3.99 V: the battery is not worn. The guard reads the PM660 fuel gauge (VBATT, IBATT) once a second while
discharging: below `lv_vbat_lo` (2900 mV) the GPU is held at 300 MHz first, then the Gold cap steps down each second; above
`lv_vbat_hi` (3300 mV) for 10 s it steps back up and the GPU hold ends at the top. Lines "LV BATTERY: ...". `lv_vbat_lo=0`: off.
Checked at 90-93 %: never fired.
