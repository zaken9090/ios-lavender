# GPU plan: Adreno 512 (a5xx) on lavender, after ios-topaz's Adreno 610 path

Base path (ios-topaz e4772911, patches 0900-0950): TopazAdreno.cpp (power, zap, SMMU, CP, ring;
polled fences) + RedwoodGPU.cpp (msm-DRM-like ioctls over IOConnect) in the kernel; userland
Mesa 25.0.7 freedreno + OSMesa (redwood-drm instead of libdrm), libtopaz-gl (eagl.c: EAGLContext
for CoreAnimation), injected into backboardd (bbd_wrap / kern.exec_inject). Boot-arg `gpu=1`.
The base builds the userland **locally on a Mac** — there is no workflow; we need our own CI job.

## What changes for A512
| | A610 (base) | A512 (lavender) | mainline reference |
|---|---|---|---|
| GPU / GPUCC / SMMU / GCC | 0x05900000 / 0x05990000 / 0x059A0000 / 0x01400000 | 0x05000000 / 0x05065000 / 0x05040000 / 0x00100000 | gpucc-sdm660.c, gcc-sdm660.c |
| GDSCs | CX 0x106c, GX 0x100c, GMU clocks | CX 0x1004, GX 0x1094, no GMU | gpucc-sdm660.c |
| gfx3d | RCG 0x101c, branch 0x1054 | RCG 0x1070 (GPLL0 src 5), branch 0x1098 | gpucc-sdm660.c |
| CP microcode | one SQE (a630_sqe) | PM4 + PFP (a530_pm4.fw, a530_pfp.fw) | a5xx_ucode_load, a5xx_hw_init, a5xx_me_init |
| HW init | a612_hwcg, a6xx UCHE | a5xx_hw_init (VBIF, UCHE, GMEM, protect), a512_hwcg | a5xx_gpu.c |
| zap | PAS 13, region 0x55B15000 | PAS 13, lavender region from DT, a512_zap.mdt/.bNN (device-signed) | a5xx_zap_shader_init |
| ids for Mesa | 610 / 0x06010001 / GMEM 0x21000 | 512 / 0x05010200 / 0x44000 | a5xx catalog |
| userland | framebuffer fetch on | `glfetch=0` (fd5 has no FBFETCH) | — |

## Steps (each with a kernel-log signal)
1. Addresses + power (GCC branches, CX/GX GDSC, gfx3d from GPLL0) → GDSC on, RBBM_STATUS sane.
   **Done 2026-11-25** (patch 1009, lv_gpu=7): needs the GX rail voted over RPM (smpb3 vlvl) and the
   gfx LDO head switch (BHS, 0x506e01c) on and unclamped, else unclamping GX stops the display + touch.
   GX PWR_ON shows only after the unclamp. RBBM_STATUS 0x1, always-on counting, scratch r/w ok.
2. Chip id → 0x05010200 (from DT qcom,chipid; a5xx has no id register).
3. Zap (PAS 13) → init_image / mem_setup / auth_reset = 0.
   **Done 2026-11-25** (patch 1011, lv_gpu=8): firmware travels in the payload's ramdisk slot
   (tools/mkpayload.py --fw, never in the repo), with a zeroed 64 KB zone handed to mem_setup.
4. SMMU pass-through (gpu_identity=1) → GFSR 0.
   **Done 2026-11-25** (patch 1012, lv_gpu=10): SMR0 = SID 0 exactly, S2CR0 -> CB0, CB0 M off.
   The SMMU global space is emulated by the hypervisor: only plain asm ldr/str work (compiler
   ldp/writeback accesses hang), only entries below NUMSMRG (3), no attach-impl-defs.
5. PM4/PFP, a5xx_hw_init, ring, ME_INIT → "CP up".
6. Self-test CACHE_FLUSH_TS → fence value in memory.
   **Steps 5-6 done 2026-11-25** (patch 1013, lv_gpu=11): A512 a5xx_hw_init, PM4/PFP + ring in low RAM
   (0x95400000), ME_INIT, SET_SECURE_MODE 0, PKT4 scratch write and CACHE_FLUSH_TS fence all complete.
7. Ids 512 / 0x05010200 / 0x44000 → RedwoodGPU published.
   **Done 2026-11-25** (patch 1014, gpu=1): TopazAdreno's hardware layer on the A512, GPU pool moved to
   0xA1000000 (free low RAM), empty-submission fence self-test done; UI fps unchanged (4.5 / 13.0).
8. Userland CI (macOS runner: Mesa freedreno + OSMesa, redwood-drm, libtopaz-gl, inject) → into the root → UI drawn by the GPU, bench.
   **Works 2026-11-25** (patches 1016-1019, gpu=1 glfetch=0): unlocks, Settings 28.6 fps (CPU: 13.0),
   home 7.3. The stall was memory: released IOSurface views kept as zombies (256 per client) held
   their whole pixel buffers, 1.2 GB wired of 1.95 GB (CollectionsPoster 914 MB, PosterBoard 300+),
   so the UI paged code in from disk, throttled. 1019 keeps only the state page: wired 1700 -> 219 MB.
   Open: scrolling shows stale rows (CA draws only damage; earlier work's glpreserve), home 7 fps.
   Display (2026-11-25): 1020 MDP shows GPU pool frames directly (frame ~11 ms after the tick, was
   ~900 ms: CPU copy into the splash, seen as a slow top-to-bottom wipe); 1021 QSEED3 scales
   1125x2436 to 1080x2340. **Scaling is NOT final (user, 2026-11-25): try other variants later** -
   e.g. 750x1624 @2x upscaled, 828x1792 (1031), native panel size, other
   QSEED3 filters/preload; pick by sharpness and fps.
   Earlier note - **Partial 2026-11-25**: GL draws the lock screen (FD512), but no unlock, frames 0.5-1.5 s late,
   then a hang. Plan (from a review of the earlier work, ios-lavender patches 1018-1036 and
   userland commits; each port asked for first):
   a. **Pool descriptors as sub-ranges of the chunk's**.
      Our tree still makes a descriptor of its own per buffer; its last unmap destroys the device
      pager and backboardd's render thread waits in vm_object_destroy for good - their "lock-screen
      freeze" a minute or two after boot. Test: gpu=1 glfetch=0, unlock + bench.
   b. GPU hang report + recovery (1036) - if a. is not all of it.
   c. Userland defaults: FD_MESA_DEBUG=sysmem (home 36->45 fps there), glorder=2, glsolid, glzero,
      cheaper surface_changed (was 15% of backboardd).
   d. Surface arena (1018/1019): the GPU reads app/SpringBoard surfaces in place, no 11 MB copy.
   e. Threaded Mesa context + its three freedreno fixes.
   f. Picture correctness: framebuffer-fetch emulation, blur fixes (glsync, glpreserve, ds8).
   g. Later: 750x1624 scaled scanout (1028/1029), vsync rate (1033), ipc speed (1035).
9. Later: SMMU translation, interrupts, GPU clock 600+ MHz (GX voltage vote), render straight into display surfaces.

## GPU hang (xnu 1139, 2026-11-27)

- Seen in 11 logs: "TopazGPU: no answer", RBBM_STATUS 0x8..001c1 / 0xc50801c3 (HI, RAS, RB, PC_DCALL
  busy: a draw that never ends), CP_HW_FAULT 0, SMMU no fault; afterwards every submit failed with -60
  (ETIMEDOUT, ring full): black or frozen screen, power key dead (run c1138: hang at fence 13, lock screen).
- 1139: full dump at a hang (IB2, STATUS3, scratch, ring at rptr, IB1/IB2 dwords; gpu_hangdump=0 off) and
  recovery as Linux a5xx_recover (RBBM_SW_RESET_CMD 0x43, CP restarted, fences written done; gpu_recover=0
  off, at most 20 a boot). Run h1139r1: hang at fence 2918 inside an IB2 of 2782 dwords (rem 2094,
  CP done fetching IB1) -> "recovery done", UI went on (33 fps, 465 submissions / 5 s), home screen fine.
- Open: the cause (a draw in backboardd's IB2; decode the IB2 from the dump), RBBM_STATUS after the reset
  still 0xc00003c1.

## Hang hunt and fps levers (2026-11-27, kernels 1140-1141, userland 45927392351)

| Run | Change | Home fps | Settings fps | Hang |
|---|---|---|---|---|
| h1139, h1139r1 | base (300 MHz, sysmem) | 10-11 | 37-43 | 1 of 2 |
| f600 | gpu 600 MHz | 11.2 | 45.4 | yes |
| fgmem / f600g | glgmem=1 (tiles) | 19.6 / 22.7 | - / 25.7 | yes; side-swipe flicker (user): rejected |
| cg1-cg3 | gpu_hwcg=0 (1140) | 9.6-28.6 | 40-45.6 | none in 3 |
| u1, u2 | + userland blur/colour fixes, MADVISE, LTO | 24.6 / 8.8 | 49.3 / 47.2 | none |
| r1 | + lv_rpm_scale=1 lv_ddr_khz=1804800 (1141) | 14.3 | 51.8 | none; memcpy 2050 -> 2524 MB/s |

- gpu_hwcg=0 (all GPU block clocks on): 6 boots in a row without a hang (before: about one a boot). Next: find
  the block whose gating hangs (bisect the a512_hwcg table) so gating can stay on elsewhere.
- Home fps varies a lot between runs (8.8-28.6) with the same setup: the bench's home phase is not stable.
- Userland: dock and search pill correct again (were white/yellow).
- Settings shot during scrolling shows doubled text; lv:shot mixes frames in motion, static shots are clean.

## Kernel CPU, App Library (2026-11-27, kernels 1142-1145)

- 1142/1144: `sweetsample=kernel_task` prints SMT lines (CPU ms of each kernel thread per round, name, stack);
  our driver threads are named after their functions.
- 1143 (`sweetfb_latch_sleep`, default 1): the presenter slept 100 us at a time for the MDP latch (~16% of a
  core while drawing); now it sleeps until ~200 us before the panel frame ends (INTF_1 line counter; panel
  frame measured from its frame counter: ~6.8 ms, 148 Hz). Presenter out of the top list.
- 1145 (`sweettouch_edge`, default 1): the NT36672A event line rests low and pulses high, so touch read 65
  bytes of bit-banged I2C every 12 ms forever (11% idle, 26% touched). TLMM now latches the rising edge
  (INTR_CFG 0x76, no GIC); read on edge, finger down, or every 250 ms. Idle kernel_task 14% -> 6%
  of a core, touch_thread 2%. Real fingers not yet checked by the user (injected taps bypass the chip).
- Home phase of the bench now swipes into the App Library (Suggestions filled): 13-16 fps on every kernel
  incl. 1143 again (l2) - phone state, not a regression. backboardd frames there take 2-5 ms; GPU 600 MHz
  (m1: 14.5-16), lower DDR (d1b: 13.3) and GMEM (g1: 9.0, Settings 33) do not move it. The limit is
  upstream of the GPU (CA commits); SpringBoard stacks need a symbolicated shared cache (not set up).
- glgmem=1 measured again: slower (home 9, Settings 33-34) - rejected on speed as well.
- Lower DDR: Settings 58 -> 38-44, so Settings is memory-bound; keep 1804800.
- 1146 (`modem_idle_ms`, default 8): the modem watch loop sleeps 8 ms after 500 ms without glink traffic
  (from 30 s on); modem thread 80 -> 25 ms per 6 s. Modem, Wi-Fi, LTE bars came up as before.
- Static home with the cellular "searching" bars animating: backboardd draws 60 fps (51% of a core).
- 1148/1149 `sweetprof=NAME`: IPI sampling profiler (live pc of the target's running threads, user and
  kernel), report by image. `tools/cpuframe.ps1` = Settings scrolling, backboardd CPU per frame.
  backboardd while scrolling Settings: ~18 ms CPU a frame (80-97% of one core) - CPU-bound. User samples:
  libOSMesa 39%, QuartzCore 33%, libtopaz-gl 9% (surface_changed 3.3%, image_of walk ~2%), Espresso?
  9% (attribution doubtful), dnssd+corecrypto 5%. Next: Mesa offsets with the mesa-symbols artifact;
  QuartzCore needs the dyld shared cache symbols.
- An earlier work's backboardd findings, checked against this base: async flush (OSMesaFlushSync at frame
  end), SubImage refill, glorder=2-style ordering, sampled surface_changed, MADVISE, LTO: already here.
  Ported now: glsolid (patch_solid.py, one-colour full-viewport quads skipped or cleared, +27% home fps
  there), image_of index, eagl -O2. Not taken: lower render size (picture quality).- Kernel part of backboardd samples (1149): mostly at ml_set_interrupts_enabled (the IPI lands when
  interrupts come back on: time with interrupts off, caller unknown); next: kernel lr in the report.
- Shared-cache symbols: WSL has /root/ipsw/systemos.dmg (apfs-fuse -> /mnt/systemos), the dyld cache
  copied to /root/dsc, `ipsw` in /usr/local/bin; `ipsw dyld symaddr ... --image X` dumps, tools/dscsym.py
  names the profiler's pieces (slide = run-time image base - cache __TEXT address).
- backboardd while scrolling Settings (pf5/pf6, symbols): QuartzCore 34% = CA's layer-tree update
  (HitTestTree::append_layer_node, Updater::prepare_layer0/layer_node, LayerNode alloc/delete); Mesa 37%
  flat (fd_submit_append_bo, _mesa_use_program, state validation); malloc/free 8.5% ("Espresso" in 1149's
  report = libsystem_malloc), memcmp/memset 2.8% ("dnssd"), pthread_mutex 2.2% ("corecrypto"); eagl 9%.
- patch_bbdnano.py: the wrapper's execv lost launchd's nano-allocator spawn flag (xnu adds
  MallocNanoZone=1 only for posix_spawn with attributes); now set in the environment (bbdnano=0: off).
  nanov2_malloc in use; backboardd 18.1-19.4 -> 17.0-17.8 ms CPU a frame, fps 53/43 -> 55/51 (nz2).
- glsolid, image_of index, eagl -O2 (userland 45984996010): no measurable change in ms a frame (pf5);
  screenshots pixel-identical (dock max diff 1 level).
- Hangs: 3 boots with sweetprof= (pf3, nz1, pf6) hung or lost lv:shot later; without it (nz2) stable.
  sweetprof stays diagnostic only (opt-in); cause not found (last lines: failed contiguous scans + zone_gc,
  which also show in good runs).
- Red corner (user photos 2026-11-27): a red square with a white quarter circle at the panel's top-left,
  on the boot logo and on a hung screen. Not in iOS's frames (no red there in any lv:shot); so it is in the
  buffer VIG0 shows when no iOS frame is (console shadow / splash). Not drawn by the shim (text only) nor by
  our patches (no such colour); next: dump that buffer's corner, check ABL's layer mixer / border colour.
- Bisect of today's GPU hangs, wrong textures (Photos icon drawn as Phone) and stalls: eagl built -O2
  (userland 45980620775..45988478727). Kernel 1147 + old userland: stable; -O1 + nano (+/-): stable,
  4 benches each, 0 hangs (o1, o1n, o1k). eagl stays -O1 (undefined behaviour somewhere in eagl.c).
- Known-good now: kernel run-45979058523 (to 1149), userland 45999741177 (nano malloc in the backboardd
  wrapper; glsolid and image_of removed: no gain), boot-args as before. Bench cl/clb/clc: home 27.3-27.8,
  Settings 51-57, 0 GPU hangs; screenshots clean. sweetprof's "hangs" were all on -O2 userland.
- Bench (tools/bench.py) now drags slowly like a finger by default (2 s drags, earlier work's bench.sh);
  --fast = the old flicks. lv:swipe steps every 8 ms (xnu 1151, lv_swipe_ms). Slow-drag numbers (g0b-d,
  kernel 1151, userland 46003048295 with glzero=0): home 13.4-13.9, Settings 51.6-53.2, 0 hangs.
- xnu 1150 (sweettouch_down_ms=1, sweettouch_down_max=30): with a finger down, touch reads each report
  when its edge comes (was every 8 ms on its own clock: uneven steps, judder with a slow real finger).
- glzero (patch_zero.py, : 2 GPU hangs then a stall in the first boot (z1); with
  glzero=0 stable. Off until reworked (the shade still flickers).
- Touch was the finger judder (2026-11-27): one report read took ~53 ms (delay() in the bit-banged I2C
  blocked for tens of us per wait) -> ~17 reports/s. 1153 spins the waits (4.2 ms a read), 1154 reads
  32 bytes (fingers 1-5) + sweettouch_half_us, 1155 half_us 1 by default: 1.3 ms a read, a report every
  8.3 ms, 0 bus errors in 1745 reads. User: Settings scroll by finger without judder or tearing (sw0).
- glzero v2 (zeros uploaded instead of a framebuffer clear): no hangs (tt1, zk); with glzero=0 the home
  screen flashes black (user, sw0) - keep glzero on. The switcher had flickered on the build without
  it; with v2 no flicker (user).
- Open: app switcher's cards on the left (Phone) are purple, also with glzero=0 (ui_sw0_6_shot);
  the first rows tear for a frame or two when a scroll starts (user saw it on the panel with the bench's
  drag; not caught by lv:shot); home background black for a while after boot until a few lock/unlock.
- Settings scrolling artefacts found from the user's videos (2026-11-27) and lv:shot during momentum /
  overscroll jerks: (1) stale bands of old rows = glpreserve's copy of the last frame (2/8 shots; 0/16
  off) -> patch_nopreserve.py, off by default (glpreserve=1: on); (2) reused cells with stale or
  half-new pictures ("Код допуску" icon a red striped grid, label a grey smear, 3/8 shots) = the
  sampled surface sum missed redraws -> patch_sumfull.py, full sum by default (glsumfull=0: sample);
  0/12 and 0/8 shots after. Userland 46017997725 (nd1): Settings 55.9-57.2 fps slow drag, 0 hangs.
  tools/ghost.ps1: Settings short drags with shots.
- CORRECTION (same evening): lv:shot sent the scanned buffer over ~0.5 s while CoreAnimation reused it,
  so shots in motion mixed frames; the "stale bands" that turned glpreserve off were that. 1156 makes
  lv:shot wait (presenter frozen until sent; lv_shot_freeze=0: old) - but frozen frames also upset CA's
  buffer cycle, so shots during a freeze still showed doubled rows while the user saw none by eye.
  Judge motion artefacts by eye/video. User (sm1: kernel 1156, userland 46025789290, glpreserve=1):
  Settings scrolling by finger fine without screenshots. glpreserve is ON by default again
  (patch_nopreserve.py removed). patch_sumfull.py now: full sum below 1 MB (glsummb), sample above -
  the whole-surface sum made the home screen judder (wallpaper-sized surfaces).
- App Library pulled down (user video 18-58-15): when the search keyboard slides away, some frames keep
  an old picture of the keyboard at the bottom (the bottom flicker; also Settings overscroll, switcher).
  CA_DISABLE_DIRTY_REGIONS=1 for backboardd: no change in draws a frame (removed). glpreservelog +
  lv_swaplog (xnu 1158, userland 46040112491; run pl1): 161 of 163 preserve copies go between the two
  swapped display surfaces (2<->4), 2 copy the frame into display-sized offscreen targets never shown
  (2->95, 2->109: snapshots? the switcher's purple cards?). Open: the stale keyboard band itself.
- GPU hangs again on 2026-11-27 evening, now sometimes NOT recovered ("recovery FAILED: RBBM_STATUS
  c00003c1 rptr 0 wptr 9", rb1; ag1 hung at fence 98 with STATUS3 0x00500000): black screen with the
  backlight on until reboot. Seen with userland 46025789290 / 46040112491; 46027949301 + xnu 1159 gave
  4 clean benches (rb2) - known-good for now. Next: a stronger recovery (GPU power cycle when the soft
  reset does not get the CP going) and the hang's cause (still open since 1139).
- Metrics (xnu 1160/1161, 2026-11-27 night, kernel run-46053107226 + userland 46027949301): a line a second
  with every core's load, the load average, the Gold clock, core/GPU temperatures, **GPU busy share**
  (RBBM_PERFCTR_RBBM_0, countable 6), submissions, recoveries, memory, battery V/I (LVM), CPU by process
  (LVP), measured core clocks (LVK); tools/metrics.py (table, CSV), bench line with a summary per phase,
  tools/lvcmd.py for `lv:peek` / `lv:pmic` / `lv:gold`. What they show (runs m1, m4a, m4L91/73/115):

  | Gold clock | home (App Library) | Settings slow drag |
  |---|---|---|
  | 2208 MHz | 13.5-14.2 fps, GPU 94-99 %, CPU 234-256 % | 50.8-52.4 fps, GPU 71-76 %, CPU 219-259 % |
  | 1747 MHz | 13.9 fps, GPU 97 % | 49.3 fps, GPU 73 % |
  | 1401 MHz | 14.0 fps, GPU 97 %, CPU 250 % | 47.3 fps, GPU 69 % |

  - **The GPU (300 MHz) is the limit**: the home phase does not move with the CPU clock at all, Settings
    loses 8 % for 37 % less clock. In Settings the GPU works 13.8 ms a frame (71 % at 51.6 fps): no room
    for 60 at 300 MHz. Home: the GPU is busy all the time and each frame waits 55 ms for it.
  - CPU use does not follow the clock either: backboardd 110-138 %, SpringBoard 88 % (home) at any of the
    three clocks. Its work is not bound by the core clock (memory traffic or waiting busily) - to profile
    (sweetprof) in the App Library.
  - Heat 55-62 C in the bench, 42-47 C idle; battery +450..530 mA out under load, -100 mA idle.
  - 600 MHz for the GPU does not work now: `lv_gpu_mhz=600` votes rail level 0x180 (acked) but PM660L S3
    stays 848 mV (LVPMIC), the GPU hung at fence 22 and the second recovery failed (m3). `gpu_mhz=600`
    alone (TopazAdreno) only changes the reported MAX_FREQ on lavender, not the clock - and that boot
    (m2, real 300 MHz) had 14 hangs + backboardd SIGSEGV after each, while boots without it had 0 hangs in
    6 benches. To check: what user space does with MAX_FREQ, and how the stock rail (CX level per gfx
    corner: 0x100 for 588 MHz, 0x140 for 647) really gets raised.
- CORRECTION (2026-11-27, late night, xnu 1162, runs n1-n3): the GPU clock is **not** the limit either, and
  600 MHz does not lack voltage.
  - 600 MHz set live (`lv:poke 5066074 501`, `lv:poke 5066070 3`) or at boot with `lv_gpu_mhz=600` alone:
    0 hangs in 4 benches, no artefacts, CX (PM660L S3) 852-856 mV as at 300 MHz. fps do not move:
    home 15.6-16.8 (15.2 at 300), Settings 49.4-50.1 (50.3 at 300).
  - The hangs of m2 / m3 came with `gpu_mhz=600` (TopazAdreno: on lavender it only changes the MAX_FREQ
    reported to user space): 2 boots with it hung, 3 without it did not. Do not pass it; why user space
    hangs on it is open.
  - So neither the Gold clock (1401..2208 MHz) nor the GPU clock (300 / 600 MHz) moves fps: what limits
    is something that scales with neither - memory traffic or fixed waits in the frame pipeline. The LVM
    GPU share is computed with the 300 MHz the driver believes (capped at 100 %): at 600 MHz it reads
    double; to fix (read the gfx3d RCG).
  - RPM requests on the rails from the host (`lv:rpm rwcx 0 vlvl N`, also rwmx, swen, vfl; stock: CX is
    resource "rwcx" 0, not smpb3): all acked, PM660L S3 / S5 read the same right after each, but after
    the series (it included a vote DOWN to level 64) the GPU stopped and the scanned buffer was garbage
    (user photos, screenshot ui_garb). Never vote a rail down from the host; which request did it is not
    known (no log was kept). TWRP 3.7.0 for lavender does not start on this phone (black screen), so the
    Android side is read from the stock kernel sources.
  - Gold: 1747 MHz (L 91) is now the default, in the shim and the kernel (`lv_gold_l=115` gives 2208
    back). Bench at 1747: home 15.2, Settings 50.3, 0 hangs (n2a).
- xnu 1163 (kernel run-46064163663, runs p1a/p1b): one lock for the PMIC bus - the metrics' fuel-gauge
  reads collided with the keys thread's reads (2-6 key events nobody pressed per bench since 1160: the
  volume slider twitched, user; 0 before 1160, 0 again now). The LVM GPU share now uses the real clock:

  | GPU clock | home | Settings |
  |---|---|---|
  | 300 MHz | 14.8 fps, GPU busy 94 % | 50.3 fps, busy 74 % |
  | 600 MHz | 15.9 fps, GPU busy 96 % | 49.7 fps, busy 65 % |

  Twice the core clock and the GPU is busy for the same share of the time: its time goes into memory,
  not into its own logic (sysmem rendering: every blend reads and writes DRAM; glgmem=1 gave home
  19.6-22.7 against 11 before it was rejected for flicker). The lever for the home screen is the
  memory path (tiled rendering without the flicker, bus/DDR), not the GPU or CPU clock. 300 MHz stays
  the default (less heat for the same fps).
- xnu 1164 (LVG line: the GPU's own counters) and 1165 (thermal guard), kernel run-46068017640. Baseline
  to compare every later optimisation with (user, 2026-11-27; bench q1a, Gold 1747 MHz, GPU 300 MHz;
  the bench line now carries Mpx/frame, mem wait, tex miss):

  | per frame | home (App Library), 14.1 fps | Settings slow drag, 51.7 fps |
  |---|---|---|
  | pixels passed by the render backend | **55.1 M** (20 screens of 2.74 M) | **20.0 M** (7.3 screens) |
  | texture cache line requests / misses | 30.1 M / 6.9 M (23 %) | 3.5 M / 0.88 M (25 %) |
  | memory read beats for textures | 4.98 M | 0.78 M |
  | memory requests, wait each | 54 098, **253 cycles** (0.84 us) | 7 516, **268 cycles** |
  | GPU time waiting for memory | 64 % | 35 % |
  | render backend stalled on a full FIFO | 138 % of the clock (summed over pipes) | 100 % |
  | shader ALU working / busy | 92 % / 191 % | 96 % / 146 % |

  The GPU draws many screens' worth of pixels a frame and every memory request costs ~0.85 us; that
  product is the frame time on the home screen. Next: which draws make the 7 and 20 screens (ours:
  the preserve copy is one of them) and why a request waits that long (DDR / BIMC really at 1804 MHz?
  kernel memcpy 1776 MB/s at Gold 1747 MHz, 2500 at 2208).
  Thermal guard checked with lv_therm_hi=55: Gold stepped 1747 -> 1401 -> 1113 MHz by itself (r1); even
  at 1113 MHz the bench gave home 15.0, Settings 48.7.
  Open: boot r2 (same kernel, default limits) stopped answering over USB ~50 s after the UI was up
  (host writes time out, then no log); r1 and q1 ran their benches. Cause not known yet.
- 2026-11-28 night, kernel run-46071568759 (to 1166: recovery halts the VBIF before the reset, tries
  twice) + userland 46074724297 (patch_damage.py: glpreserve=2, glinuse=MS, in-use counter).
  - Where the pixels go: a plain frame passes exactly one screen (2.76 M at 60 fps), so the counter is
    real. Without the preserve copy (glpreserve=0, s1): Settings 20.0 -> 18.0 Mpx, 51.0 -> 53.7 fps;
    home 56 -> 51.5 Mpx, 13.7 -> 15.6 fps. The copy is ~10 % of the work; the rest is CoreAnimation's.
  - glpreserve=2 (copy only the box the other surface lacks): first version changed nothing (most
    frames' first draw has the scissor off: 3355 of 4207 display frames, box 0,0 1125x2436 in 835)
    and left orange/pink bands behind icon labels on the home screen (user video 23-56-56). Second
    version (no copy when the scissor is off, the complement of the box otherwise) is built but not
    judged yet. Opt-in only; default is the whole copy.
  - **87 % of display frames begin in a surface the panel still shows** (4328 of 4970, bench v1a:
    IOSurfaceIsInUse at the frame's first draw into a display surface). CoreAnimation has two display
    surfaces; SwapEnd returns at once, so it starts frame N+1 in the surface that is on the panel until
    frame N has latched. The preserve copy and the draws happen in view: the trembling / lagging
    bottom of the screen, the torn first rows of a scroll, likely the stale band at the bottom.
  - glinuse=20 (wait until the display lets the surface go): Settings 50.3 -> 32.8 fps (the frames no
    longer overlap), home unchanged (14). Proves the cause; not a fix.
  - Plan for the fix: CoreAnimation draws into one canvas that is never scanned (no preserve copy
    needed: it always holds the last frame); at the frame's end the canvas is copied (one screen, what
    the preserve copy costs today) into one of three scanout buffers that is neither on the panel nor
    waiting, and that buffer is shown. Needs eagl (texture substitution, end-of-frame copy) and the
    kernel (three scanout buffers, "show this one for the surface swapped").
  - s2 boot (gltrace_draws=11): three GPU hangs, the third recovery failed (old code), garbled picture
    (user video 23-35-46). r2 boot: USB stopped answering once; did not repeat in 8 later boots.
- **Frames are no longer drawn where the panel shows them** (xnu 1167, kernel run-46077885435 + userland
  46079146807, runs w2a/w2b). CoreAnimation draws a display frame into a texture of its own and eagl
  copies it into the surface at the frame's end (the "mirror" blit): that copy was what landed in a
  surface on the panel. The copy now goes into one of four scanout surfaces of ours that the display
  does not hold, the swapped surface names it (IOSurface value "lv-show"), and the kernel shows the
  named one. No copy added.

  | | before (v1a) | waiting, glinuse=20 (v2) | scanout surfaces (w2) |
  |---|---|---|---|
  | display frames begun in a surface in use | 87 % | (waited out) | **0 %** (0 of 9033) |
  | Settings slow drag | 50.3 fps, 20.7 Mpx | 32.8 fps | 50.5 fps, 19.8 Mpx |
  | home (App Library) | 14.9 fps, 53.7 Mpx | 13.9 fps | 13.7 fps, 56.4 Mpx |
  | memory wait / texture misses | 259-266 cyc / 23-25 % | same | 255-267 cyc / 23-25 % |

  9032 of 9033 copies went to a scanout surface, none had to fall back; 0 GPU hangs; screenshot of
  Settings correct. With glinuse=20 the user saw the tremble gone (and fewer fps); the scanout build
  is to be judged by eye next. glscan=0 turns it off, sweetfb_show=0 makes the kernel ignore the value.
  Still open by the user's eye: purple cards in the app switcher.
- 2026-11-28 01:10: the user checked the scanout build by finger - the tremble at the bottom and the
  torn rows are gone ("все зникло"). Scanout surfaces stay the default.
- Tiled textures in Mesa (glenv=FD_MESA_DEBUG=sysmem,ttile, run x1): a tear at boot and "many problems
  with the screen" (user); memory wait 216 cycles (255-267 without), texture cache misses 34 % (23-25 %).
  Rejected: picture.
- 2026-11-28 02:20, copies per shown frame (bench w2a): **9.7 mirror copies for every frame shown on the
  home screen**, 1.6 in Settings - eagl copies the display frame out at every glFlush / glFinish and
  CoreAnimation flushes many times a frame. That is ~27 of the 56 Mpx of a home frame. Fix in work
  (userland/gpu/patch_swaphook.py): copy once, when CoreAnimation swaps (libtopaz-inject interposes
  IOMobileFramebufferSwapBegin and calls redwood_eagl_before_swap). State: userland 46084039497 -
  the hook costs time (Settings 43.2 fps, 22.7 Mpx against 50.5 / 19.8) but never puts a copy off and
  logs nothing (0 put off, 0 at the swap; bench aa1a). Not understood yet. Known-good userland stays
  46079146807; the phone has 46084039497 installed now.
- Opening Messages by hand (build y1): 15 GPU hangs in a row, 14 recovered (new recovery: bus halt
  acknowledged, try 1 each time), one failed, backboardd crashed: flicker, tears, a blue screen (user,
  video 01-48-05). After a first hang the GPU hangs again within 10-30 submissions ("rem 231"). Not
  reproduced on the confirmed build yet.
- The night's "USB stopped answering" was an empty battery (3551 mV under load, the phone drains
  ~500 mA under iOS on a PC port). The phone is parked in fastboot between tests now (quick.ps1 -Park,
  tools/charge.ps1; bench line shows the lowest mV).
- 2026-11-28 03:00, **copy put off at CA's mid-frame flushes** (userland 46088292756, patch_flushwho.py;
  kernel run-46089146012 to 1169). The swap hook (patch_swaphook.py) is removed: dyld interposing does
  not reach calls between shared-cache libraries. glwho=1 (bench ab1) names two glFlush callers in
  backboardd: c0x1882d278c (from c0x1884f6048) once per shown frame (count = SWEET FPS) and
  c0x1884b62e0 (from c0x1884b186c) ~10 a frame on the home screen. glskip=c0x1884b62e0 (bench ab2),
  now the default (glskip=0: off):

  | | before (ab1) | glskip (ab2) |
  |---|---|---|
  | home (App Library) | 14.6 fps, 51.2 Mpx/frame | **20.6 fps, 32.5 Mpx** |
  | Settings | 56.5 fps, 20.6 Mpx | 58.2 fps, 19.7 Mpx |
  | memory wait / texture misses (home) | 264 cyc / 23 % | 233 cyc / 22 % |
  | GPU busy (home) | 97 % | 92 % |

  Static screenshots of Settings and the home screen correct; 1 GPU hang in the ab2 bench (recovered).
  The user's eye check of motion is still owed.
- GPU hang storm after Messages (usblog-y1-after), decoded: 13 of 15 hangs are CP_OPCODE_ERROR
  (CP_INTERRUPT_STATUS 1, RBBM_STATUS 0x800001c1: no block busy), the CP stops in the fixed IB1
  prologue (rem 231 = 112 dwords fetched, the ROQ full behind a halted ME); one is a real VPC/UCHE
  pipeline hang (0xc30001c3). IB1 memory at the time of the dump holds a different stream (an IB2's
  draws) - command memory rewritten while queued is the first suspect. Init registers match msm's
  a512 branch. xnu 1169 logs the opcode (CP_PFP_STAT) at the next such hang.
- 2026-11-28 03:15, bench ab3 (kernel run-46090709916, userland 46090704194: glskip by default, no
  boot-arg): home 18.9 fps, 30.4 Mpx/frame, memory wait 232 cyc, texture misses 22 %, 0 GPU hangs;
  ~10 copies put off for every one made. The Settings phase got no frames: iOS's "Cellular Issue
  Detected" alert came up late and covered it (screenshot), not a stall. Battery now from the gauge:
  21 %, 37.0 C, charging. Opening Messages from the host failed (lv:tap and a held lv:swipe on its
  icon in the dock and the App Library left the screen as it was; the alert's OK took the same tap):
  the hang-storm check still needs the user's finger or a look at why.
- 2026-11-28 03:30, what a home-screen frame draws (GL trace ac2: gltrace_at=50 gltrace_frames=60,
  tools/tracearea.py; tools/steps.py drives the phone - it wakes the display first: iOS turns it off
  after ~10 s idle and the framebuffer keeps the last frame, which is why host taps "did nothing").
  A shown frame is ~9 flushes. Into the display surface (fb5/fb6, alternating): wallpaper images
  1326x1160 and 1271x1823 (p5/p29), a 256x1 gradient twice (p14/p96), a full-screen p42 pass, the
  layer contents. Between them, for every material (dock, search pill, Photos widget, 987x144,
  704x256, 284x611 surfaces) CA draws what lies below, flushes (the mid-frame flush that glskip now
  skips copying at), copies that part of the display, blurs it small and puts it back. When the App
  Library scrolls, a full-size blur runs too (1127x2438, programs 76 and 58, a new texture each time).
  These passes are CoreAnimation's own; cutting them would change the picture. Ours left per frame:
  the preserve copy (1 screen) and the copy out to the scanout surface (1 screen) of ~11.
- 2026-11-28 03:40, **purple app-switcher cards: cause found and fixed.** The cards of apps not
  running are snapshots that CA uploads as ASTC 4x4 textures (0x93b0, up to 1125x2436); drawn from
  the A509's ASTC through Mesa they are tinted purple/pink (run ac5: Phone and Safari cards lavender,
  live Messages/Settings cards right). With Mesa's ASTC extension hidden
  (MESA_EXTENSION_OVERRIDE=-GL_KHR_texture_compression_astc_ldr, run ac6) the same cards are right.
  userland/gpu/patch_noastc.py makes that the default (glastc=1: ASTC offered). Open: why the A509
  path decodes ASTC wrong (Mesa fd5 format table or the hardware's ASTC decode mode).
- 2026-11-28 03:50, bench ad1 (kernel run-46090709916, userland 46094073971 = glskip + noastc by
  default): home 21.0 fps, 34.4 Mpx, memory wait 232 cyc, texture misses 22 %; Settings 58.0 fps,
  20.5 Mpx, 277 cyc, 25 %; 0 GPU hangs. Switcher cards right without boot-args (ui_ad1_switcher.png).
- 2026-11-28 06:50, **canvas: no preserve copy** (userland/gpu/patch_canvas.py, glcanvas=0: off).
  Once CA's two display surfaces have taken turns 8 times, every texture CA has of either of them is
  one texture (glBindTexture / glFramebufferTexture2D are given the canvas for those names), so a frame
  starts from the last one without the full-screen copy. Bench ag1 (kernel run-46090709916, userland
  46108278919): home 21.2 fps, 33.2 Mpx, memory wait 223 cyc, texture misses 21 %; Settings 58.0 fps,
  17.1 Mpx (was 20.5), 246 cyc, 25 %; 0 GPU hangs; ~57-60 canvas frames a second, no frame left
  outside. Lock screen with the fading "swipe up" label clean (ui_ag1_n2.png). The copy out also runs
  with the scissor off now (CA leaves it on with its last box in 16 of 159 frames, run ag2) - a likely
  cause of stale bands, to be confirmed by eye.
  Per-frame lines (glframes=1, run ag2): 143 of 159 display frames begin with the scissor off over
  the whole surface - CA redraws the whole screen nearly every frame, so copying out only the boxes
  drawn (patch_scandamage, tried) saves nothing (100 % in every second). Home stays GPU-bound (95 %):
  the next lever is the memory path of CA's own passes (GMEM / tiled rendering without flicker).
- 2026-11-28 09:15, **the home screen is bound by memory latency, not bandwidth** (kernel 1170: LVV line
  of VBIF counters, lv_vbif / lv_vbif_sweep; userland 46109624923 = canvas + scissor fix, installed).

  | run | DDR / GPU | home | Settings | memory wait (home) |
  |---|---|---|---|---|
  | ah1 / ah3 | 1804.8 / 300 MHz | 21.1 / 22.2 fps | 59.7 / 59.5 | 225-230 cyc |
  | ah4 | **1017.6** / 300 MHz | 21.0 fps | 48.7 | 225 cyc |
  | ah6 | 1804.8 / **600** MHz | 24.6 fps | 59.0 | **497 cyc** |

  CPU memcpy follows the DDR vote (1588 vs ~2500 MB/s), the home screen does not. A request waits
  ~250 cycles at 300 MHz and ~550 at 600 even at 1-7 % GPU load: ~800 ns, fixed, in neither the GPU
  core nor the DDR. 300 -> 600 MHz giving only +14 % fits ~3/4 of the frame's GPU time being that
  wait. UCHE read traffic is small (~45 M beats/s). VBIF countables 102+103 = 104 = power counter 0 =
  VBIF clock cycles (follow the GPU clock), 105 ~0.85 of it; no byte countable identified. GMEM would
  not help a latency limit (and costs a restore/resolve per CA flush). Suspect: the GPU SMMU in front
  of all GPU traffic, whose attach-impl-defs (DT arm,smmu-kgsl) Linux writes and we never did - xnu
  1171 reads them (lv_smmu_impl=2) and writes the differing ones one by one (3).
  Result (run ai2): 8 of 12 already at Linux's values, the 4 others written without a hang - memory
  wait 227 cyc, home 22.6 fps: not the SMMU (removed, LEFTOVERS). GMEM again (ai3: home 15.3,
  Settings 32.9; with CA's mid-frame glFlush skipped, aj2: 16.3 / 33.4): slower - batches split at
  every blur read. The render backend waits on a full input FIFO ~70 % of its time (LVG rbfifo):
  blending reads the destination from memory and waits the same ~800 ns.
- 2026-11-28 10:30, **GPU DVFS 300 <-> 600 MHz, default** (xnu 1171, mk_gpudvfs.py; lv_gpu_dvfs=0 off,
  lv_gpu_dvfs_ms/up/down). The rail is voted to the 600 level at boot, a thread moves the gfx3d divider
  every 50 ms by the busy share; the thermal guard holds 300 when hot. Bench ak3 (kernel
  run-46125445657, userland 46121702037, no extra boot-arg): home **24.4 fps** (21.4), Settings 59.9,
  0 GPU hangs; current under load +65 mA home, +130 mA Settings (it goes up on 50 ms bursts). Open:
  lower the rail with the clock (votes from the AP once broke the GPU), thresholds for Settings.
- 2026-11-28 12:10, latency hunt, nothing found: the GPU's BIMC port (qport 1) is in bypass already
  (BKE_EN 0, no override; run am1), glzero=0 changes nothing (al2 25.3 / control al3 25.0 fps). With the
  SMMU in identity (M=0, no table walks), the SMMU impl-defs and the VBIF matching Linux, ~800 ns looks
  like this SoC's own GPU DRAM latency (public measurements of Adreno DRAM latency are 500-800 ns).
  In the home bench all four cores are at 100 %: backboardd ~100 % (one core), SpringBoard ~80 %, the
  rest daemons still busy after boot (the bench starts at the lock screen).
- 2026-11-28 12:20, **backboardd on the home screen** (profile pf7: sweetprof=backboardd, 40 s of slow home
  swipes with tools/uishot.py --noshots, ~26 fps): 16384 samples, user 12983 / kernel 3401. libOSMesa 3353
  (flat: slab_destroy_child, fd_submit_append_bo, _mesa_use_program...), QuartzCore 3119 (CA's layer-tree
  update), **libtopaz-gl 2503, of it surface_changed 1941 = 15 % of backboardd** (Settings: 3 %): ~1000 in
  the full sum of surfaces below 1 MB, ~700 in the word-every-512-bytes look at big ones, ~200 in the
  sixteenth; malloc ~300. Kernel: at interrupts on again (caller unknown). 8 IOSurfaces shared, 139
  copied - each copied one is added up every frame. patch_sumfast.py (four hash chains + prefetch, same
  decisions) and glsharewhy=N (why a surface is copied) in userland 46134608630.
- 2026-11-28 13:00, surface sums: patch_sumfast.py (kept, no picture change) cut surface_changed from 1941
  to 1533 samples (pf7 -> pf8, -21 %: the sum waits on memory more than on the multiply). Home fps does
  not show it: the same build gave 26.4 (an1) and 24.5 (ap1) - the home bench spreads +-1 fps, judge CPU
  changes by the profile. glsharewhy (an1): 132 copied for format (A008 alpha masks 115, LA08, RGhA),
  43 BGRA refused - by the kernel, not Mesa: with gpu_identity a surface is shared only if physically
  contiguous (RedwoodGPU surfaceBuffer), app/IOSurface memory is 16 KB pages. Mesa's 256-byte pitch rule
  relaxed (freedreno-pitch64.patch, ao1) shared only 3 more surfaces and Settings fell to 51: removed.
  Next idea: the kernel says whether a surface's pages were written (pmap modify bits) instead of eagl
  adding them up - exact and no memory reads; safe for IOSurface-owned wired memory only (clearing the
  bit on pageable client memory can make the VM drop dirty pages), so first count summed bytes by kind
  (wrapped client memory vs own).
- 2026-11-28 13:20, what bounds the home bench (it drags into the App Library: a full-screen blur every
  frame): the GPU passes ~700 Mpx/s at 300 MHz (ak1: 21.4 fps x 33.0 Mpx) and ~805-830 Mpx/s at 600 MHz
  (ak3, ap1 LVG rbpass) - a fixed pixel rate through memory, RB stalled on its FIFO ~72 % and on the
  CCU ~19 % of its busy time, SP 91 % busy with 27 % ALU work. Trace ac2 by blending (tools/tracearea.py):
  ~80 % of the pixels are drawn with blending off, so the destination read is not the main cost. a5_hw_init
  matches Linux's A509/A512 branches (UCHE ways, CP thresholds, ECO bits, hbb). Next with the phone:
  glsumstat=1 (userland 46138626617) and a fresh per-draw trace of an App Library frame.
- 2026-11-28 13:40, **GPU DVFS off by default again** (xnu 1171 regenerated, lv_gpu_dvfs=1 turns it on).
  Runs al1 and aq1 (2 of 13 boots since it was the default) hung within a second of a 300 -> 600 step
  under boot load ("no answer", RBBM_STATUS e70091c1 / c50801c3, STATUS3 00700003 / 00540000); al1's
  reset worked once, aq1's failed ("recovery FAILED: RBBM_STATUS c00003c1 rptr 0 wptr 9"): black
  screen, every submit -60. The rail vote (smpb3 0x180) is acked but PM660L S3 reads 852-856 mV at
  either clock (runs n1-n3): 600 MHz runs at the 300 MHz voltage. Voltage first (PLAN S4).
  User's manual test of run-46125445657 + userland 46134608630: no tearing / flicker / shake, but dips
  everywhere, Settings too. glsumstat (aq1, before the hang): own small 45 looks 3969 KB 1899 us a
  second on the lock screen; nothing wrapped - to repeat in Settings and the App Library.
- 2026-11-28 14:10, **smoothness is measured by late frames now** (tools/late.py over SWEET FPS lines), not
  by the average: Settings at "59.5 fps" has 4-8 % late frames and only 0-31 % of its seconds clean.
  What was found (docs/CORES.md, section 3): not a lack of cores; Gold 2208 MHz halves the late frames;
  backboardd's GL frame is short (1.4 ms median) and 86 % of late frames start late; every IOSurface
  creation hunted for contiguous memory and failed slowly (xnu 1172: backoff); the panel runs at ~61.5 Hz
  against a ~59.3 Hz free-running tick for CoreAnimation (sweetfb_lock=1 alone is worse: 48-56 fps).
  Kernel run-46139734915 = 1171 with DVFS off by default (bench as1 / as2 / at1 / au1: 0 hangs).
- 2026-11-28 15:00, smoothness, what the runs say (Settings slow drag, tools/late.py; fps / late frames /
  clean seconds; second line of a pair = second bench of the boot, background quiet):

  | runs | kernel, args | Settings |
  |---|---|---|
  | ar1, ar2 | 1171 (DVFS off) | 59.6 / 5.4 % / 6 %; 58.8 / 8.3 % / 6 % |
  | as1, as2 | + lv_gold_l=115 (2208 MHz) | 59.3 / 8.7 % / 6 %; 59.8 / 4.1 % / 31 % |
  | at1, at2 | + sweetfb_lock=1 (old lock) | 56.1 / 11.6 % / 0 %; 53.3 / 14.8 % / 0 % |
  | av1, av2 | 1172 (contiguous backoff) | 54.2 / 13.0 % / 0 %; 53.6 / 15.6 % / 0 % (a "bad boot") |
  | aw1, aw2 | 1173, sweetfb_lock=1 | 59.1 / 5.3 % / 6 %; 57.4 / 6.7 % / 0 % |
  | ax1-ax3 | 1173, lock + 2208 MHz | 58.7 / 6.4 % / 18 %; 59.3 / 4.6 % / 18 %; 59.1 / 4.2 % / 18 % |

  - xnu 1172: a failed contiguous request costs 30-49 ms on the application's thread ("1 failed in 30 ms,
    44 skipped"); with the backoff 1-2 a bench instead of 28.
  - "Bad boots" (ao1, av1 / av2; Settings 49-54 fps, 19.5-20 Mpx per shown frame against 17.6): the GPU
    passes the same pixels a second, so backboardd draws its ~60 frames and ~7 a second are not shown in
    their own panel frame. It holds for the whole boot and came with the free-running tick (57-58 ticks a
    second against the panel's 60: the timer is re-armed after its handler). xnu 1173 takes the tick from
    the panel by default; no bad boot in the two boots with it (too few to be sure).
  - The floor of ~4-5 % late frames is left in every configuration (lock, Gold 2208, GPU 300 or DVFS,
    quiet or busy background); they are spread evenly over frame numbers (not eagl's 20-frame line).
    Next: who is late in those frames - the application's commit or backboardd's own preparation.
- 2026-11-28 15:40, kernel run-46143474635 (1171 DVFS off, 1172, 1173 tick from the panel by default) with
  userland 46138626617: ay1 Settings 59.9 fps, 8.2 % late (busy boot); ay2 57.0 / 6.3 % / 26 % clean;
  ay3 (--fast: flicks, iOS scrolls on by itself) 55.4 fps, 13.7 % late - more late frames the faster the
  list moves, so they are made by the work for new rows (application + backboardd CPU), not by the touch
  path. Known-good now.
- 2026-11-28 15:45, wallpaper (user: a red-black gradient on the lock screen after boot, a black home
  background, the blue wallpaper comes late). Two things in the logs:
  - **AegirPoster** (the Astronomy wallpaper's extension) dies on every start, ~47 times in 10 minutes:
    "NSInvalidArgumentException -[__NSArrayM insertObject:atIndex:]: object cannot be nil" in
    -[NUNIAegirRenderer _renderOffscreenSceneWithScene:viewport:commandBuffer:frameBufferIndex:
    drawableTexture:] <- CLKUIMetalQuadView snapshot <- -[PRRenderer scene:willConnectToSession:options:]
    (stderr through sweetnull=...,AegirPoster; stack with ipsw a2s, run az1). It renders with Metal and
    there is none here. PosterBoard starts it again every ~5-10 s; each death runs ReportCrash (up to
    56 % of a core for seconds, seen inside the Settings bench ar2).
  - **CollectionsPoster** (the default blue wallpaper) was killed in the ar boot with "extension check-in
    timeout" (as ScreenTimeWidget, PhotosReliveWidget, LockScreenPeople in every boot): the first minute
    after boot has all four cores at 100 % and the extension does not answer in time; it also asks for
    AppleM2ScalerCSCDriver (not there). Until it is started again the background is black.
  Not changed yet: removing AegirPoster would be switching a function off (it cannot work without Metal).
- 2026-11-28 16:40, **PLAN S3 step 1: the Gold clock follows the load** (xnu 1174, mk_cpudvfs.py, kernel
  run-46146359049; lv_cpu_dvfs=0 off). Steps 1113.6 / 1401.6 / 1747.2 / 1958.4 / 2150.4 / 2208 MHz; a
  touch report asks for the top step at once (held 1.5 s), otherwise the busiest core's share over 100 ms
  (>= 70 %: top; lower: the step that fits, after 3 periods); the thermal guard moves a cap. No voltage
  change (868 mV as XBL leaves it). Runs ba1-ba3 (Settings: fps / late / clean seconds; temperature):
  ba1 59.3 / 7.4 % / 0 %, 59 C (busy boot); ba2 58.6 / 4.2 % / 6 %, 58 C; ba3 (--fast) 55.9 / 11.2 %.
  Fixed 2208 MHz gave the same late frames at 61-68 C (as2, ax1-ax3); fixed 1747 MHz 6.3-8.3 %. Time at
  each clock: 80-99 % at 2208 while benched, 14-18 % at 1113 between the phases; idle (75 s): 100 % at
  1113 MHz, cores 1-3 %, 46-47 C, the battery charging at 118-121 mA. 0.1-0.3 steps a second, none failed.
- 2026-11-28 18:00, **the Gold rail: how its set point is written** (PLAN S3 steps 2-3; runs bb1, bc1).
  - PM660 S2 and S3 (0x1700 / 0x1a00, slave 1): single-byte writes to 0x40 / 0x41 are acknowledged and
    ignored (bb1), a two-byte write to S2 as well (bc1). A two-byte write (WDATA = mV, command
    (0x40 << 4) | 1) to **S3 changes both** (S3 and S2: set point and in-force 868 -> 864): S3 is the master
    phase. S1 (Silver, 0x1400) takes its own two-byte write (872 -> 868 -> 872). Channels 53 (S2), 66
    (S3), 27 (S1), all owned by the application CPU. Upper limit registers 0x68 / 0x69 = 1396 mV.
  - The cluster's SAW (0x17812000, version 0x40010001 = v4.1 layout: VCTL +0x900, AVS +0x904.., PMIC_STS
    +0xc18, ID +0xc04 = 0x2020016f) never sent anything (VCTL 0, PMIC_STS 0): not used here.
  - Array power mux: mode 0x179d0010 = 0, status 0x179d0018 = 0: on MX, as it should be below 872 mV.
  - GPU mem-acc 0x01fcf004 = 0: already the value for 465 MHz and up - not what hangs the 300 -> 600 step.
  - **Do not drive the SPMI arbiter with lv:poke from the host**: the third hand-made write (S3 back to
    868 mV: data register, then the command, two USB commands apart) reset the phone into MIUI - the
    data register is not the channel's alone (it read back what was written on another channel), so
    something else's data went out as the set point. In the kernel the two writes are one step under
    the SPMI lock (lv_pmic_word). The phone is alive (MTP "Redmi Note 7"); it needs the keys to get
    back to fastboot.
  - xnu 1175 now writes S3 only and checks S2 follows; xnu 1176 adds 885 / 937 / 948 mV for 1958 / 2150 /
    2208 MHz through the mux (lv_cpu_volt=1 lv_cpu_volt_hi=1). Both off by default, not run yet.
- 2026-11-28 18:50, the Gold rail from the kernel (kernel run-46150089038 = to 1176; runs bd1, be1-be3, bf1-bf2):
  - bd1 (lv_cpu_volt=2): S3 written 864 mV in one write under the SPMI lock: S2 and S3 864 / 864, back to
    868: fine.
  - **be1-be3 (lv_cpu_volt=1): the rail follows the clock down, three benches, no failure**: 768 mV at
    1113 MHz, 828 at 1747, 868 from 1958 up ("| 768 mV mx" 25 s, 828 2 s, 868 135 s). Settings 58.9 / 58.0 /
    56.4 fps, late 5.7 / 6.0 / 10.5 % (flicks) - as without it; 54-59 C.
  - **bf1-bf2 (lv_cpu_volt=1 lv_cpu_volt_hi=1): NOT stable.** The mux answered (status 3) and 2208 MHz ran at
    "948 mV apc", but in that boot backboardd died twice, the GPU stopped answering 7 times (recovered
    each time: "rec 7/0"), the benches fell apart (home 9 fps over 3 s) and after ~2 minutes the kernel
    stopped (USB device still listed, no lines, no answer to lv:fastboot) - the user's keys again.
    Corrupted work on the cores, not heat (66-71 C). Suspects: the array supply is switched while the
    cores run at 1113 MHz from their PLL (msm8996's APM driver moves the CPU clock source to GPLL0
    around the switch: "clock source override"; the OSM does the switch inside its own sequence), or
    memory settings for the top corner that we do not know (the OSM table's last column: 1 at 1113 MHz,
    2 up to 2150, 3 at 2208). lv_cpu_volt_hi stays off; 2208 MHz stays on 868 mV, where it has been stable.
- 2026-11-28 19:40, the Gold rail, continued (kernel run-46150089038):
  - bg1 (lv_cpu_volt=1): the GPU stopped during boot at frame ~8 (300 MHz, Gold 2208 MHz / 868 mV for the
    10 s before; "gpu 100 %, sub 0, rec 0/0", no report, no recovery) - the old unrecovered boot hang
    (PLAN P3), the kernel alive. Not counted against the rail (but note: one of four lv_cpu_volt boots).
    "Phone dead" was a bench.py of the stopped quick.ps1 still holding the USB device: kill stray python
    before judging (probably the same in bf2).
  - bh1-bh3 + idle (lv_cpu_volt=1): clean, 5 minutes with 3 idle. Idle at 768 mV is no different from
    868 mV: 46-47 C, charging 116-128 mA (was 118-121). The gain of the lower rail is not measurable
    at idle; it stays off by default.
  - **bj1 / bj2 (lv_cpu_volt_hi=1, lv_cpu_max_l=102): 1958 MHz at 885 mV on APC is stable** - 81 s at
    "885 mV apc", the mux going both ways, no crash, rec 0/0. So the mux is not what broke bf1.
  - What is different at 2208 MHz in stock: the memory setting ("mem-acc") level 3. The OSM's registers
    (0x179c2000..) read 0x00070000 everywhere (TZ's), but msm8998 - the same KBSS block, same addresses,
    same APM registers - names them in its DT: qcom,perfcl-apcs-mem-acc-cfg = 0x179d1368 0x179d136c
    0x179d1370, values 0 0 0x80000000 (level 1) / 0 0 0 (2) / 0 0 1 (3). Here they read 0 0 0: level 2,
    right for 1401..2150 MHz. xnu 1176 now sets 0x179d1370 = 1 with the 2208 MHz step (at 937 mV, then
    948), and 0 again on the way down (lv_cpu_acc=0: off, then nothing above 937 mV).
- 2026-11-28 20:30, **the stock voltage for the top Gold clock works** (kernel run-46154931008 = 1176 with
  the mem-acc level; lv_cpu_volt=1 lv_cpu_volt_hi=1): three boots (bk1-bk3 with 90 s idle, bl1-bl2,
  bm1-bm2), ~230 s at "948 mV apc acc 3", ~120 s at "768 mV mx acc 2", steps both ways through 872 mV (mux)
  and 937 mV (mem-acc): no backboardd / SpringBoard crash, rec 0/0, no rail error. Settings 58.3-59.7 fps,
  late 3.3 % (bk2, quiet) / 7.5 % (bk1, busy boot). Heat under load 62-72 C (868 mV: 57-60 C, fixed
  2208 MHz 61-68 C); the thermal guard's limit is 85 C. What broke bf1 was level 2 at 948 mV; 1958 MHz /
  885 mV on APC with level 2 (as stock) was clean (bj1 / bj2).
  Both rail modes are the default now (xnu 1175 / 1176 regenerated): lv_cpu_volt=0 or lv_cpu_volt_hi=0 off.
- 2026-11-28 20:35, the Photos widget stays a grey placeholder (user, screenshot ui_bk4_home.png).
  PhotosReliveWidget is started twice in the first minute after boot and killed both times with
  "extension check-in timeout" (as ScreenTimeWidget, LockScreenPeople, sometimes CollectionsPoster = the
  blue wallpaper): the first copy was still in its own start (-[_EXRunningExtension _startWithArguments:]
  -> swift_getSingletonMetadata), the second waited for LaunchServices (_LSCopyServerStore -> a
  synchronous XPC reply from lsd). In that minute all four cores are busy 41 of 85 seconds and these are
  low-priority processes: they do not get to check in in time. Nothing starts the widget again in the
  next five minutes. On an iPhone this is what the efficiency cores are for (PLAN S2), besides a lighter
  boot (the AegirPoster crash loop, ReportCrash).
- 2026-11-28 21:20, **known-good: kernel run-46156626975 (to 1176, rail modes default) + userland
  46157593238 (patch_quietlog.py; installed)**. bn1 / bn2 with the default kernel: "948 mV apc acc 3" with no
  boot-arg, no crash - but a bad boot (Settings 49.9 / 49.1 fps, 12.0 / 10.4 % late) although the tick
  comes from the panel: so not the tick. In bn2 nine of the ten seconds with a 110-200 ms frame gap are
  the seconds in which backboardd wrote eagl's every-200-frames summary (~60 lines from the drawing
  thread); memory state and the poster crash loop were the same as in good boots. patch_quietlog.py:
  the periodic eagl lines only with gllog=1. Four boots after it (bo1, bp1, bq1, br1; first bench of
  each boot, busy): Settings 56.9 / 58.9 / 58.6 / 58.9 fps, late 10.0 / 7.1 / 6.4 / 9.4 % - no bad boot
  in four (they were 4 of ~18 before; not yet proof).
- 2026-11-28 22:10, **PLAN S4: the GPU's voltage and clock, what stock does** (stock DT, gpucc-sdm660.c,
  clk-alpha-pll.c, rpm-smd-regulator.c from the Xiaomi lavender-p-oss tree; reads on the phone, run bs1):
  - The GPU has no rail of its own: gfx_corner's vdd-supply is a stub; the core sits on **CX** (PM660L S3,
    RPM resource "rwcx" 0) through the GX head switch (all corners allow-ldo-mode 0). Stock votes a CX
    level per clock: 160 / 266 MHz 0x40, 370 0x80, 465 0xc0, 588 0x100, 647 0x140, 750 0x180 (sent as
    swen 1 + vlvl in one request).
  - **This chip's speed bin: fuse 0x7841a0 = 0x10f80000 -> 0x87: the table ends at 647 MHz** (647, 588, 465,
    370, 266, 160); 700 / 750 MHz belong to bins 0x92 / 0x9d / 0.
  - CX reads 848 mV (PM660L S3 0x350) with our old vote (smpb 3, level 0x80), 852 after rwcx 0 vlvl 0x140,
    0x180, also with swen 1 first: it does not move, so it is held at its top by others (the DDR at its top
    clock, the modem); MX 908 mV. The voltage 647 MHz needs is there. (An earlier vote down to level 64
    did take the rail away from the GPU: the RPM does listen.)
  - Clocks: stock takes every GPU clock from GPU PLL0 / PLL1 (gpucc + 0x00 / + 0x40, alpha PLLs, VCO = 2 x
    clock, RCG source 1 / 3, divider 2) and ping-pongs between them; GPLL0 (source 5) is only a parent.
    XBL leaves both off but set: PLL0 L 61 alpha 0.25 = 1176 MHz (588), PLL1 640 MHz with post divider
    (160). We ran 600 MHz as GPLL0 / 1 and changed the divider on the running source.
  - GFX mem-acc (0x01fcf004 bit 0) = 0: the value for 465 MHz and up - right for a CX that stays high.
  - xnu 1177 (mk_gpupll.py): GPU PLL0 for a fixed lv_gpu_mhz (588, 647) and as the governor's top
    (lv_gpu_hi=647), the RCG moved between GPLL0 / 2 and PLL0 / 2; CX voted on rwcx 0 as well.
- 2026-11-28 23:10, S4 runs with kernel run-46161087934 (xnu 1177, GPU PLL0):
  - bt1 (lv_gpu_mhz=588): "PLL0: 588 MHz x 2 locked (L 61 alpha 0x4000000000)", RCG cfg 0x103; home 24.1 fps,
    Settings 59.0, rec 0/0, 70 C.
  - **bu1 (lv_gpu_mhz=647): PLL locked (L 67), but the GPU stopped within ~20 s** ("no answer" at fence
    724, recovery FAILED), backboardd died twice, the user saw artefacts on the panel. Back at 300 MHz
    the picture is clean (ui_bv1_2_unlocked.png). So with CX at 848 mV the limit is between 600 and
    647 MHz: 848 mV is the NOM level's voltage (stock: 588 MHz), and 647 needs the next level.
  - CX does not follow our votes: rwcx 0 swen 1 + vlvl 0x180 (active set), also with the DDR at 1017 MHz
    (bv1): PM660L S3 stays 0x350 (848 mV); rwmx the same (S5 908 mV). The RPM acks without an error
    (our reply parser does read "err" messages).
  - The GX power switch is as stock leaves it in BHS mode (PWRSWITCH_CTRL 0x3e, status 0x28 = 3:
    BHS_EN_REST_ACK set); our comment in TopazRpm.cpp numbers the bits one too high, the result is right.
  - Next (kernel being built): the CX vote in both RPM sets - the bus and DDR votes that do take effect
    are written to the sleep set as well.
- 2026-11-29 00:20, S4 continued (kernel run-46162780845 = 1177 with CX voted in both sets):
  - CX stays 852 mV (PM660L S3 0x354) with rwcx 0 swen 1 + vlvl 0x180 in both sets (bw1), and for any
    active-set level 0x100 / 0x140 / 0x180 / 0x200 voted afterwards from the host: something else holds it
    there, above or at our vote. The RPM does act on our regulator requests: "ldob 3 swen 1" switched the
    fingerprint LDO (PM660L L3) on at once (status 0x94), "uv 3000000" moved it 3008 -> 3000 mV, "swen 0"
    switched it off.
  - **Never send "uv" (or "corn") to rwcx / smpb 3**: "lv:rpm rwcx 0 uv 900000" got no answer and after it
    the RPM answered nothing at all (every later request FAILED by timeout) until the reboot.
  - Stock DT comment: "PM660L S3 + S4 - VDD_CX supply". Here S4 (0x31d00) is off (status 0, enable 0, set
    point 848 while S3 is at 852: not tracking). If the rail is meant to have two phases and runs on one,
    it sags under the GPU's load at the top clock - a candidate for why 647 MHz stops (bu1) while stock
    rates this chip (bin 0x87) for it. Not tested (the board may have one phase; the RPM owns the rail).
  - **GPU governor 300 <-> 588 MHz from GPU PLL0: seven boots (bx1 by1 bz1 ca1 cb1 cc1 cd1), ~90 steps up,
    rec 0/0, no backboardd crash**; home 24.3-25.3 fps (300 MHz fixed: 21-22), Settings 57-60 fps; 71 C
    and 840-880 mA in the busy first bench. The old stepping (GPLL0 divider on the running source) stopped
    the GPU in 2 of 13 boots. Default again (xnu 1177 regenerated: lv_gpu_dvfs=0 off, lv_gpu_hi=588).
- 2026-11-29 00:45, **known-good: kernel run-46165677545 (to 1177: GPU governor 300 <-> 588 MHz from GPU
  PLL0 by default, Gold governor and rail) + userland 46157593238 (installed)**. ce1 / ce2 with no extra
  boot-arg: home 25.1 / 25.2 fps, Settings 59.7 / 58.8 fps with 6.0 / 3.7 % late frames, rec 0/0, no crash;
  68-69 C and 805 mA in the busy first bench, 63 C / 614 mA in the second. Open for S4: 647 MHz (CX held
  at 852 mV; is PM660L S4, the rail's second phase in the stock DT, meant to be on?).
- 2026-11-29, **647 MHz: voltage, phases, stock recipe** (runs cf1, cg1; reads only, no PMIC writes):
  - CX (PM660L S3) and its slave phase S4 (0x31d00) are owned by the RPM (SPMI channels 146 / 149, owner
    EE 4; the Gold pair PM660 S2 / S3 is ours, EE 0). S4 is set up as S3's slave (0x4B 0x82, 0x53 1, PS and
    FREQ registers as the Gold pair's slave) but switched off (0x46 0, status 0); both phases in PWM (0x45 7).
  - The RPM does not add S4: rwcx "ma 3000" and "ma 8000" acked, S4 stayed off (also under GPU load).
  - CX scales: 784 mV idle (0x310), 848-852 mV top. vlvl 0x180 (turbo), 0x1a0 (turbo without CPR) and 0x200
    all give 848 mV: that is the RPM's ceiling for this chip. RPM rail stats (0x290178): cx at corner 6 of 7.
  - GFX CPR fuses (row 65 at 0x784208 = 0x0700084210850000): every open-loop fuse is 0x10 (= -0), so the
    reference voltages hold: 870 mV at 588 MHz, 925 mV at 647. But stock never uses them: the GFX LDO is off
    (fuse row 73 LDO-enable bits 0, cpr-corner-allow-ldo-mode 0) and the GPU runs on CX through the BHS;
    stock only votes CX nom_l1 (0x140) for 647 - at most the 848 mV we already have. So stock runs 647 MHz
    on this chip at the same voltage and with the same single phase.
  - GPU PLLs: CONFIG_CTL already 0x4001055b (stock), USER_CTL_U 4. Stock gfxfreq-corner: 647 -> corner 6.
  - What differs from stock at 647: GPU clock gating (we run gpu_hwcg=0 since 1140: all block clocks on ->
    more current and heat, 70 C when 647 stopped). Next: 647 with gpu_hwcg=1 (ch1).
  - ch1 (647 MHz fixed, gpu_hwcg=1, kernel run-46165677545): booted, PLL0 locked, UI up; ~17 s into the bench
    (gpu 99-100 %, rec 0/0, 71-75 C) the whole phone stopped: log silent, USB enumerated but every write
    failed (errno 121), lv:fastboot impossible - the user's keys needed. Worse than 647 with gpu_hwcg=0 (bu1:
    GPU stop, system alive). Gating does not make 647 hold; the two causes cannot be told apart from one run.
  - ci1 (620 MHz fixed, gpu_hwcg=0): full bench clean, rec 0/0, no crash, max 74 C; home 24.7 fps, Settings
    59.3 fps (6.8 % late). cj1: 635 MHz next.
  - cj1 (635 MHz fixed, gpu_hwcg=0): the GPU stopped at fence 47 while the phone was still starting (55 C,
    cold), recovery failed, bench "no frames". So the edge lies between 620 (holds) and 635, and heat is
    not what sets it.
  - Our A512 init matches KGSL's a5xx_start (MEQ/MERCIU, ROQ, UCHE, PC/RB ECO, dp2clockgating quirk) and the
    gating table is the same value for value. One difference: KGSL's a5xx_regulator_enable() for A512 halts
    the SP input clock (RBBM_CLOCK_CNTL 0x55) while the gating table is written; we wrote it with the clock
    running (and ISDB_CNT 0 instead of 0x180 with gating off). xnu 1178 (mk_gpuhwcg2.py) takes KGSL's
    sequence. Plan: gating on at the default 300 <-> 588 MHz for hangs first, then 635 / 647 with gating.
  - ck1 (xnu 1178, gpu_hwcg=1, governor 300 <-> 588): GPU hang at fence 17 (recovered), Settings 50.9 fps.
    KGSL's sequence does not stop the gating hangs: 1178 removed (LEFTOVERS).
  - **Result for 647 MHz (2026-11-29):** not reachable now. The RPM gives CX at most 848 mV and owns both
    phases (S4 stays off whatever we ask); at that voltage this chip holds 620 MHz (ci1, full bench) and
    stops at 635 (cj1, at once, cold) and 647 (bu1, ch1). The chip's own GFX fuses ask 870 mV at 588 and
    925 mV at 647, so the edge near 620-630 fits the missing ~50-75 mV. 620 MHz brought no measurable gain
    (home 24.7, Settings 59.3 vs 25.1-25.2 / 58.8-59.7 with 300 <-> 588), so the default stays 300 <-> 588
    (lv_gpu_hi=620 can be set by hand). Left: clock gating (finding the block that hangs) would cut the
    GPU's current; a higher CX only through the RPM (unknown request) - no AP writes to RPM-owned PMIC
    peripherals.
- 2026-11-29, **gating hang hunt** (xnu 1178: boot-arg gpu_hwcg_mask, one bit per block group; kernel
  run-46174092350):
  - cl1, mask 0x407 (SP TP UCHE + top level), governor 300 <-> 588: the whole phone froze during start-up
    (backboardd frame 19, gpu 300 MHz, 67 C): log silent, USB writes fail (errno 121), keys needed. So a
    block in SP / TP / UCHE / top hangs; half B (0x7f8) not yet run.
  - cm1, mask 0x400 (top level only): two benches clean (slow + fast), rec 0/0; Settings 59.2 / 56.8 fps,
    home 24.2 / 26.1. The top level is not it. cn1: SP + top (0x401).
  - cn1, mask 0x401 (SP + top): two benches clean, rec 0/0; Settings 58.8 / 57.2 fps. SP is not it. co1: TP.
  - co1, mask 0x402 (TP + top): no hang, rec 0/0; but Settings 55.2 / 52.8 fps with 9.1 / 18.7 % late
    frames (TP gating may cost frames). cp1: UCHE.
  - cp1, mask 0x404 (UCHE + top): two benches clean; Settings 60.0 / 56.8 fps. So SP, TP and UCHE each hold
    alone, but together (cl1) the phone froze: one boot each, so either chance or the sum (many blocks
    waking at once). cq1: half B (0x7f8).
  - cq1, mask 0x7f8 (half B: RB CCU RAC TSE_RAS GPC VFD HLSQ + top): two benches clean; Settings 58.9 /
    56.0 fps. The hang needs SP / TP / UCHE together. cr1: all but TP (0x7fd; TP alone also cost frames).
  - cr1, mask 0x7fd (all but TP): two benches clean; Settings 60.0 / 57.5 fps, 5.8 / 9.0 % late, home 25.1 /
    37.0. Candidate: gate everything but TP. cr2: the same again.
  - cr2, mask 0x7fd again: two benches clean; Settings 59.1 / 57.1 fps. All but TP: 2 boots, 4 benches, no
    hang. cs1: 635 MHz fixed with 0x7fd.
  - **cs1, 635 MHz fixed + mask 0x7fd: two benches clean** (without gating, cj1, the GPU stopped at once);
    home 26.2 / 38.3 fps, Settings 59.3 / 56.4. Gating does lift the edge. ct1: 647 MHz with 0x7fd.
  - **ct1, 647 MHz fixed + mask 0x7fd: two benches clean, max 74 C**; home 25.8 / 38.4 fps, Settings 59.0 /
    56.1. So 647 MHz was stopped by the current of an ungated GPU, not by the voltage alone. cu1: governor
    300 <-> 647 (lv_gpu_hi=647) with 0x7fd.
  - cu1, governor 300 <-> 647 (lv_gpu_hi=647) + 0x7fd: two benches clean, 32 steps up / 31 down; Settings
    58.8 / 56.7 fps, home 25.4 / 26.3, 71 C. xnu 1179 (mk_gpu647.py): mask 0x7fd and lv_gpu_hi 647 by
    default (588 stays the default when gpu_hwcg=0). Boot-arg gpu_hwcg=0 must no longer be passed in tests.
- 2026-11-29 21:00, **known-good: kernel run-46178104383 (to 1179: GPU 300 <-> 647 MHz with clock gating on
  for all groups but TP, by default) + userland 46157593238**. cv1 with no GPU boot-arg: governor 33 ups /
  33 downs, rec 0/0; home 25.5 / 37.6 fps, Settings 59.6 / 57.1 (6.8 / 11.1 % late), 67 C and 791 mA in the
  busy first bench (gating off at 300 <-> 588: 68-69 C, 805 mA). With mask 0x7fd: 6 boots, 12 benches
  (cr1 cr2 cs1 ct1 cu1 cv1), no hang. Open: TP gating (froze together with SP + UCHE; alone it cost frames).
- 2026-11-29, **TP gating** (kernel run-46178104383, 1179 defaults otherwise):
  - cw1, mask 0x7fb (all but UCHE, TP gated), governor 300 <-> 647: two benches clean; Settings 58.7 / 57.6
    fps (no loss this time). So the freezing pair is TP + UCHE. Lead: we select and read UCHE / TP / SP / RB
    performance counters every second (LVG line, 1164); KGSL and Linux turn gating off before reading some
    GPU registers. xnu 1180: lv_gpu_ctr=0 leaves them unselected and unread. Next: full mask 0x7ff with
    lv_gpu_ctr=0.
  - cx1, kernel run-46180130362 (1180), full mask 0x7ff + lv_gpu_ctr=0, governor 300 <-> 647: two benches
    clean; Settings 59.3 / 56.0 fps. cx2 repeats it. xnu 1181 (mk_gpuctrungate.py): the counters are read
    with TP and UCHE clocked (their clock controls 0 for the read, under the GPU lock), to keep LVG.
  - cx2 (same as cx1): GPU hang at fence 307 (recovered), Settings 51.9 / 53.8 fps. Gating TP with UCHE hangs
    the GPU with or without the counters; 1180 / 1181 removed (LEFTOVERS). Result: TP stays ungated
    (mask 0x7fd by default, 1179); its gating brought no measurable gain in current or fps.
    Known-good stays kernel run-46178104383.
- 2026-11-29, **S5: what late frames really are** (kernel run-46178104383, userland 46181687410):
  - The kernel's "late" (a swap more than 20 ms after the one before) counts presentation jitter: seconds
    of 60-61 frames in ~1005 ms still showed 1-10 "late" with a longest gap of 20-25 ms. A frame is shown
    at the next panel tick, so the honest count is ticks without a new frame = second / 16.67 ms - frames
    (tools/late.py now prints it). Settings slow drags: 1-4 % of ticks (cy1: 11 of 1027, 12 of 17 s none);
    fast flicks: 7-8 % (cy1b 59 of 732; cv1b 104 of 1278). The old 4-8 % "floor" is mostly jitter.
  - userland patch_pace.py (glpace=1): a line a second on backboardd's frames. Its "frames" include
    every frame_end of backboardd's contexts (~200-300 a second), not only display frames; of its late
    ones most began late (start 162 vs long 37 in pg1): the time before the first GL call - CA's layer
    tree update - not the GL work or the GPU.
  - pg1 (sweetprof=backboardd, 246 s of fast Settings flicks, 58.0 fps, 4.2 % ticks without a frame):
    QuartzCore 28 % (Updater::prepare_layer0 / layer_node / prepare_layer, HitTestTree::append_layer_node,
    LayerNodeAllocator / delete_node: CA rebuilding its layer nodes each frame), libOSMesa 28 % (flat:
    _mesa_use_program, fd_submit_append_bo, state validation), kernel 18 %, libtopaz-gl 8 %, malloc ~5 %.
    backboardd 108-143 % of a core, Preferences 38-49 %, biomed / wifid / chronod 12-17 % each.
    xnu 1180: sweetprof_full=1 prints every sampled piece of the 4 busiest images (tools/mesasym.py).
    xnu 1475: sweetprof_ustk=N (1..12) walks each user sample's frame-pointer chain (AT S1E0R in the interrupt,
    an unmapped page ends the walk) and prints "u stk" lines, the return addresses found in most samples. The img
    names on those lines can be wrong inside the shared cache: take the slide from a known image (its run-time base
    minus its __TEXT address in `ipsw dyld macho`) and name the addresses with `ipsw dyld a2s CACHE ADDR-slide`.
  - pg3 (kernel 1181 = 1179 + profiler threads): the GPU hung at start-up with the gating signature
    (RBBM_STATUS 800001c1, IB1 rem 231) and again after each of 20 recoveries: 14 fps. Temperature (44 C)
    and battery as in the 12 clean boots with mask 0x7fd (cr1 .. pg2: no hang). xnu 1182 (mk_gpusafe.py):
    on the first recovery with gating on, gating off and top clock 588 MHz for the rest of the boot.
  - pg4 (kernel 1182, by thread, 155 s of fast flicks, 58.3 fps, 3.8 % ticks without a frame, rec 0/0):
    CoreAnimation's display thread (com.apple.coreanimation.display.primary) 10804 of 16384 samples -
    busy all the time: QuartzCore 4206, libOSMesa 2786 (Mesa's GL front end), libtopaz-gl 1294 (eagl),
    kernel 1296. Mesa's driver thread (gdrv0, threaded context) 3311 runs beside it, not in the way;
    render-server 483. So the frames are lost on one thread: CA + Mesa front end + eagl. Levers: Mesa
    without GL error checks (glenv=MESA_NO_ERROR=1, cz1), less eagl work on that thread, Mesa's glthread.
  - cz1 glenv=MESA_NO_ERROR=1: no measurable change (fast flicks 7.8 % ticks without a frame vs 8.1 %).
  - cz2 glenv=mesa_glthread=true: "osmesa: glthread NOT on". Mesa 25.0.7 _mesa_glthread_init needs the
    screen caps map_unsynchronized_thread_safe and allow_mapped_buffers_during_execution; freedreno does not
    set the first (its unsynchronized maps take a transfer from the frontend thread's slab child). Mesa's
    frontend is 26 % of CA's display thread (pg4), the thread that loses the frames. userland
    freedreno-glthread.patch: the cap set, and PIPE_MAP_THREAD_SAFE maps (glthread's uploads from the
    application thread) get a calloc'ed transfer that unmap frees (as radeonsi does). Test: cz3.
  - cz3 (glthread on with freedreno-glthread.patch): backboardd crash loop (sig 11, pc 0x0), console text
    on the screen (user). Removed (LEFTOVERS); userland 46181687410 installed again (da1).
  - da1 (kernel 1182, userland 46181687410 again, no extra boot-arg): GPU hang at fence 250 -> xnu 1182's
    fallback worked ("LVGPU safe": gating off, top clock 588 MHz), but the GPU hung 3 more times after it
    (same signature: RBBM_STATUS 800001c1 = CP busy only, IB1 rem 231 / 215). So these hangs are not
    gating's and not 647 MHz's: pg3 (21), da1 (4), cx2 (1) - rare boots where the GPU keeps stopping in
    the same kind of IB. Safari is started in every boot (no correlation); da1's bench ended in Safari's tab
    view (FAST page), so its fps are not comparable. Open: the cause of the CP-only hang (decode the IB at
    the hang; which process submitted it).
- 2026-11-29 00:00, **S5 state**: real dropped frames = panel ticks without a new frame: Settings slow
  drags 1-4 %, fast flicks 4-8 %. Cause: CoreAnimation's display thread in backboardd is busy all the time
  (QuartzCore 39 %, Mesa front end 26 %, eagl 12 %, kernel 12 %). Tried: MESA_NO_ERROR (no change), glthread
  (crash loop, removed). Tools: late.py ticks, glpace, sweetprof_full (1180), SPT by thread (1181).
- 2026-11-29 14:20, **647 MHz not reliable**: with 1179's defaults the GPU hung in pg3, da1, ea3 (3 of ~12
  boots), the first hang always at 647 MHz (ea3 right after boot, so its 3-minute hot test ran at 588 after
  1182's fallback, and hung once more there). pg5 (index userland, 647, no hang): the blur under the dock
  and in the App Library turned to coloured noise after minutes of scrolling. ea1 (index userland,
  lv_gpu_hi=588) and ea2 (old userland, 647, short) were clean. xnu 1183 (mk_gpu588.py): top clock 588 MHz
  by default again, 647 by hand (lv_gpu_hi=647); gating 0x7fd and the 1182 fallback stay.
- 2026-11-29 15:00, **pg6** (kernel 1183: 300 <-> 588; userland 46196312541: image index + dup counters):
  no artefacts on home / App Library; CA display thread: libtopaz-gl 1110 of 10771 samples (pg4: 1294 of
  10804 -> eagl 12 % -> 10 %); ticks without a frame 3.2 % (pg4 3.8 %). Dup counters over 171 busy s:
  glUseProgram 929498 calls, 0 the same program; glBindTexture 669178, 0 already bound; glUniformMatrix4fv
  213816, 0 the same floats; glActiveTexture 92629, 11 % the same unit; glVertexAttribPointer 88020, 0.
  CoreAnimation sends no redundant state: no filter worth adding. One GPU hang at 588 MHz with gating 0x7fd
  in the App Library (same CP signature, IB1 rem 231): the rare hangs are not 647's or gating's.
- 2026-11-29 15:05, **RAM** (user: lock screen shows a red-black gradient after boot, black wallpaper after
  unlocking): in the boot minute all 4 cores are at 100 % and free memory drops to ~20 MB (compressor not
  yet working), PosterBoard starts late and wallpaper / widget extensions die on "extension check-in
  timeout". iOS gets only the upper bank (0x100000000 + 0x7e000000 = 1.97 GB) of the phone's 4 GB; the stock
  DT's fixed reservations end at 0xa0400000 (pstore), so 0xa2000000 .. 0xffffffff is free RAM that runs on
  into the upper bank. shim/out/lavender-full-bt-ram.adt: dram-base 0xa2000000, dram-size 0xdc000000
  (3.44 GB). Also: scanout surfaces want contiguous RAM below 4 GB (SweetSurface), which never existed.
  Test ra1.
  - ra1 (dram-base 0xa2000000): booted with 2816 MB free, then hung: the low bank is not idle - the GPU pool
    is 0xa1000000 + 1 GB (TopazAdreno GPU_POOL_BASE/SIZE) and the modem pool 0xe1000000 + 16 MB; the kernel's
    RAM ran over them ("IOMemoryDescriptor physical with managed page 0xa1000000"). Free and contiguous with
    the upper bank: 0xe2000000 .. 0xffffffff (480 MB). lavender-full-bt-ram.adt now: dram-base 0xe2000000,
    dram-size 0x9c000000 (2.44 GB, +24 %). Next: ra2; later, how much of the 1 GB GPU pool is used.
  - ra2 (2.44 GB): booted fine, 2231 MB free at start (ea2: 1790), still down to ~20 MB within the busy
    minute (file cache: normal for iOS). Lock screen right after boot: the red-to-black gradient the user
    describes; home screen right after unlocking: the blue wallpaper at once (the user saw it black before).
    The lock screen gradient is not new: run e90 (2026-11-26) showed it red-to-blue - PosterBoard shows a
    gradient poster, not the lock screen wallpaper (its bottom half now black). The bench ran into a silent
    GPU stop (gpu 100 %, sub 0, rec 0/0: the known unnoticed stop), no frames. ra3: same, plus the lock
    screen again after minutes.
  - ra3 (2.44 GB): clean, rec 0/0; Settings 58.6 fps, 3.6 % ticks without a frame. Lock screen after a few
    minutes: the full red-to-blue gradient (as e90) - so the "red-black" one right after boot is the same
    gradient poster with its blue half not drawn yet. The lock screen shows a gradient poster, never the
    wallpaper (open). Default now: tools/mkadt.py and all shim/out/*.adt with dram-base 0xe2000000, dram-size
    0x9c000000 (old ones kept as *-1.97g.adt). Next for RAM: how much of the 1 GB GPU pool is used.
- 2026-11-29 16:00, **GPU hangs, decoded** (pg6 dump; same start in pg3, da1, ea3, cj1):
  - IB1 (343 dwords): CP_SET_RENDER_MODE, then 5 registers from 0x0e91 with 0x12 last (Mesa a5xx
    fd5_cache_flush: UCHE_CACHE_INVALIDATE_MIN/MAX + INVALIDATE), CP_WAIT_FOR_IDLE at 0x0c, then
    fd5_emit_restore's state and the IB2 with the draws at 0x13c. rem 231 = the CP fetched 112 dwords
    (to 0x70); with the prefetch the CP itself waits earlier: most likely the WFI right after the UCHE
    invalidate, i.e. the UCHE never finishes - as when a memory request of it is never answered.
  - rem 215 (ck1, cx2): the IB1 read back as zeros at the dump: the command buffer was freed and zeroed
    before the CP read it. RedwoodGPU defers frees of buffers named by pending submissions (fLeft), so
    the gap is not obvious.
  - xnu 1184 (mk_gpuwatchdog.py): watchdog in LavenderMetrics' thread - a submission still not done after
    lv_gpu_wd_ms (2000) is reported ("no progress") and the GPU reset, for the silent stops (gpu 100 %, sub 0).
  - ga1 (1184 + gpu_identity=0, to turn a bad GPU address into an SMMU fault with the address): the
    kernel stopped at "cp: ... allocating ring" - the translating mode does not come up; phone hung (keys).
  - gb1 (kernel 1184 run-46199173344, 2.44 GB, no extra boot-arg): two benches clean, no hang and no false
    watchdog report (no "no progress"); Settings 58.9 / 56.5 fps. The watchdog's catch itself is not yet
    seen (needs a silent stop). Known-good now: kernel run-46199173344 (to 1184) + userland 46196312541
    + ADT with RAM from 0xe2000000. Note: the zeroed IB1 in ck1/cx2 may be a dump artefact (the kernel
    reads the IB through a cached mapping; zeros from the allocation may still sit in the cache) - flush
    before the dump to tell.
- 2026-11-29 17:00, Mesa 25.0.7 a5xx: fd5_cache_flush() = UCHE_CACHE_INVALIDATE_MIN/MAX + INVALIDATE (0x12),
  then fd_wfi(); called by fd5_emit_restore() at the start of every command buffer and in tile_fini.
  Linux a5xx_submit() puts CP_SET_RENDER_MODE 0,0,0,0,0 after a submission's IBs (before CACHE_FLUSH_TS);
  our ring does not, and gives submissions back to back. xnu 1185 (mk_gpusubmitwfi.py): CP_WAIT_FOR_IDLE
  before each submission's IBs (lv_gpu_sub_wfi=1) and SET_RENDER_MODE 0 after them (lv_gpu_sub_rmode=1).
  Test plan: several boots at lv_gpu_hi=647 (where the hang came in 3 of ~12 boots) with home / App
  Library swipes.
  - hs1-hs4 (1185, 647 MHz): hangs in 2 of 4 boots, same signature; hs2's recovery failed ("ring stuck:
    rptr 0 wptr 9", RBBM_STATUS c00001c1) and the screen froze mid-swipe (user). 1185 removed (LEFTOVERS).
  - xnu 1186 (mk_gpudeeprecover.py): when the two soft tries fail, the GX GDSC is collapsed and clamped,
    then the boot bring-up runs again (GX BCR + AON reset, GDSC, unclamp, clocks, votes, zap, SMMU) and
    cp_start(); the clock governor pauses meanwhile (lv_gpu_down), ready = false keeps the metrics off the
    registers. The watchdog retries a failed recovery every 10 s, 3 times. lv_gpu_deep_recover=0 off;
    lv_gpu_deep_test=1 goes straight to the power cycle (to test it on the first hang).
  - ds1 (1186, lv_gpu_deep_test=1, 647): first hang at fence 58 (rem 231); the soft reset had worked (CP up),
    the test switch forced the power cycle: GX off fine, the bring-up stopped after "gfx BHS on"; then the
    phone hung (keys). 1186 removed (LEFTOVERS). State: kernel run-46199173344 (to 1184) stays known-good;
    the hangs' cause (UCHE invalidate never finishing) is open; at 588 MHz they are rare and the soft
    recovery cures most.
  - us1-us4 (kernel 1184, 647 MHz, gpu_hwcg_mask=0x7f9: UCHE not gated either): us1, us2 clean; us3 a bad
    boot - 7 hangs (rem 231), all caught (watchdog "no progress" works) and recovered, then right after
    "display off" the whole phone froze (no GPU line; keys). UCHE gating is not the cause. Next idea: the
    voltage - the fuses ask 870 mV at 588 and 925 at 647, we have 848: hangs rare at 588, frequent at
    647; a top clock with margin (465 MHz: 790 mV) should show none if that is it.
  - ls1-ls2 (kernel 1184, lv_gpu_hi=465: voltage margin per the fuses): ls1 clean; ls2 froze the whole
    phone as the App Library opened (no GPU report: the log just stops; keys). So the voltage is not it
    (the user: "Android runs all of it fine"). The freezes of the whole phone (ch1, cl1, us3, ls2, all in
    home / App Library) and the CP-at-WFI hangs are likely one problem in our driver / set-up, not the
    clock: next, compare with KGSL point by point (interface hang masks, fault detect, SMMU identity and
    memory attributes, power collapse of SP/TP, bus votes).
- 2026-11-29 18:30, **lead: highest bank bit mismatch**. KGSL and our a5_hw_init use the DT's
  qcom,highest-bank-bit 14 (field 1) for TPL1_MODE_CNTL, RB_MODE_CNTL and UCHE_DBG_ECO_CNTL_2. Mesa 25.0.7
  a5xx hard-codes RB_MODE_CNTL 0x44 and TPL1_MODE_CNTL 0x544 in fd5_emit_restore (every command buffer;
  both visible in the decoded hang IB1) and 0x04 / 0x344 in the blitter: field 2 - and leaves the UCHE's
  at the kernel's 1. TP / RB and UCHE then disagree on the DDR bank swizzle. xnu 1187 (mk_gpuhbb.py):
  all three at 2 (lv_gpu_hbb, default 2; 1 = as before). Test: series at 647 MHz.
  - bb1-bb4 (kernel 1187 run-46207006042, lv_gpu_hi=647 glpace=1, userland 46196312541): 4 boots, 0 hangs,
    rec 0/0, ticks without a new frame 2.2 / 1.7 / 5.3 / 3.6 %. Before 1187 about every second boot at 647
    hung (hs, us, pg3, da1, ea3). The mismatch is very likely the cause of the CP-at-WFI hangs (and maybe
    the coloured noise in blur at 647). Next: kernel 1188 (pool stats, has 1187) at defaults, then a long
    heated run at 647 looking at the dock / App Library blur before making 647 the top again.
- 2026-11-29 night, **RAM layout and the SMMU** (user: "SMMU is the ideal variant").
  - 1188: the pool's peak in use was 326 MB (bench), 359 MB with 1189's layout. 1189: GPU pool from
    0xa1000000 up to the ADT's dram-base, modem pool to stock low RAM 0x96000000; ADTs now RAM from
    0xca000000 (2880 MB for iOS, pool 640 MB). pm1: modem, Wi-Fi, BT, audio as before.
  - 1190: tr1 - the USB link stopped in the middle of a screenshot, sweet_shot_busy stayed set and every
    frame waited 3 s (the user saw panels jump and vanish). Now cleared after one wait and on disconnect.
  - 1191 (gpu_identity=0): the lavender bring-up never turned translation on (smmu_setup unused, L1 NULL:
    the old "allocating ring" hang). Now L1 from the pool, CB0 TTBR0/TCR/TCR2/MAIR, SCTLR 0x67, all SMMU
    accesses through the single-ldr/str helpers. sx1: translation fault at 0xf0009000 - TCR2.SEP was 0
    (bit 31 the sign bit: addresses from 2 GB up went to TTBR1); SEP 7 as Linux. **sx2: iOS runs fully
    with the GPU behind the SMMU**: no SMMU fault, no hang, pictures right; the pool held only 80 MB
    (screens), GPU buffers came from iOS's own RAM (mostly above 4 GiB - the GPU reaches it through the
    SMMU). Slower: home 16.7 fps (24 identity): the base makes buffers cached in this mode
    (gpu_cached=1) and pushes ~4 MB out of the cache per submission (1.3 ms). sx3: gpu_cached=0.
  - 1192/sx3-sx4: a write-combined IOBMD (sx3) stopped the phone; ordinary pages + a write-combined user
    mapping (sx4) did not stop it but the GPU hung on stale commands: IOMemoryDescriptor's cache-mode change
    (mach_make_memory_entry MAP_MEM_ONLY) refuses an IOBMD's entry and the error is overwritten, so the
    mapping stayed cached. 1193/sx5: pages made write-combined with pmap_set_cache_attributes() - phone
    stopped again. 1194 (lv_wctest=1, step by step with sleeps), wc1: the stop is inside that call.
  - **1195: XNU bug** - pmap_sync_page_attributes_phys() does flush_dcache((vm_offset_t)(pp << PAGE_SHIFT))
    with a 32-bit ppnum_t: a page from 4 GiB up became an address below the RAM, phystokv_range() panicked
    (panic log disabled: a silent stop). Apple's SoCs never get there (IO-coherent: flush_dcache is a
    barrier). Now ptoa(pp). The same stop ended sx3 and sx5, and any page-attribute change above 4 GiB.
  - **sx6 (kernel 1195 run-46234139884, gpu_identity=0)**: buffers from iOS's RAM, write-combined pages,
    no pushes per submission ("0 KB out of the cache"), no hang, no SMMU fault, pictures right.
    home 25.5 / 25.6 fps, settings 60.0 / 56.3 (identity pm1: 23.9 / 25.1, 59.4 / 55.9). The SMMU costs
    nothing. Next: drop lv_wctest, SMMU as default, display surfaces in a small pool, dram-base down.
  - Tour sxt1: app-switcher cards black (user saw it too). 1196 lv_smmu_surf bits (1 kernel-memory
    surfaces, 2 surfaces around a program's memory, given to the GPU as they are): sxt2 (0) and sxt4 (2)
    right, sxt3 (1) black - GPU-written kernel-memory surfaces read back through the CPU's cache.
  - **1197: SMMU by default** (gpu_identity 0, lv_smmu_surf 2); ADT RAM from 0xaa000000: **3392 MB for
    iOS** (2880 before), pool 128 MB (peak in use 81 MB: only backboardd's screens). dm1 (kernel
    run-46237662231): home 25.4, settings 57.0 fps, tour 3 rounds, no hang, no SMMU fault, cards right.
    gpu_identity=1 needs the *-2.81g.adt layout. Open: kernel-memory surfaces to the GPU (bit 1) once
    their pages are write-combined or invalidated after GPU writes (+~1 fps); 16 KB SMMU granule.
- 2026-11-29 morning, **647 MHz default again** (1198). hz1 (kernel 1197, lv_gpu_hi=647, 5-round tour on a
  warm phone): 0 hangs, GPU at 647 up to 100 % of the time, blur clean, home 25.8 / settings 58.8 fps
  (25.4 / 57.0 at 588: frames wait on memory, mem wait 494 cyc). d98 (kernel 1198 run-46239973058,
  defaults): 0 hangs, 647 MHz 84 % in the bench; settings 44.5 fps that run while ReportCrash /
  aggregated / axassetsd took a core each (CPU-bound, not the GPU). Decided: kernel-memory surfaces
  to the GPU (lv_smmu_surf bit 1) not pursued for now - sxt3 vs sxt4 differ by ~1 fps.
- 2026-11-29 evening, **where a frame's bytes go (UBWC share)**: userland freedreno-lvstat.patch (env
  FD_LV_STAT=1 via glenv=, a `fd-lv` line every 2 s), run lvs1 (4K kernel, 8 cores, userland 46268329020):
  the GL context's own targets (CoreAnimation's offscreen / canvas textures) take **84-95 %** of the bytes
  written, shared targets (IOSurfaces, display surfaces) 5-16 % - about 1 shared batch (the copy to the display)
  per frame. Home screen: ~4.7 GB/s written, ~190 MB a frame (~19 screens). So UBWC on the own targets would cover
  nearly all GPU write traffic (and their reads as textures); only the final copy stays linear. Next: capture
  the blob's UBWC on Android (tools/android-capture, ANDROID-CAPTURE.md 8), then Mesa a5xx UBWC.
- 2026-11-29 night, **UBWC on (Mesa a5xx, default)**: userland/mesa/freedreno-a5xx-ubwc.patch, details and the
  table in docs/UBWC-A5XX.md 10. Three boots: home 24.4 -> 30.5 fps, fast home 35.3 -> 41.7, Settings 55 -> 60,
  late frames 1.6-2.2 % -> 0.2-0.4 %. Tiled BGRA targets are written in RGBA order (RB ignores COLOR_SWAP there).
- 2026-11-29 night, **native resolution (home-screen list point 2): no cheap way.** The user space is the iPhone X's
  (D22AP): UIKit has layout / status-bar data only for real iPhone screens (first project 0061: 360x780 points
  gave the red rdar://45025538 bar), and iOS has no 1080x2340 canvas for this class. Apple's own 1080x2340
  phones (12 / 13 mini) do what we do: draw 1125x2436 and let the display hardware scale it down. Ours is
  QSEED3 in the MDP (1021): no GPU work, +~50 MB/s of display fetch. Drawing 1080x2340 directly would need
  CoreAnimation's render server to draw the whole tree at 2.88x (reverse engineering QuartzCore), for at most
  ~8 % fewer pixels. Not pursued; the GPU-side levers (points 3-5) come first.
- 2026-11-29 late night, **point 3: the static prefix of a display frame is drawn once** (userland/gpu/patch_memo.py,
  boot-arg glmemo, default 2; mkeagl.py emits a hook per GL entry). GL trace tr1: every home frame repaints the
  wallpaper poster (256x1 gradient + five shape textures + a 1082x1226 group) before anything else. Stage 1
  (glmemo=1, measuring: shadow-state draw signatures, texture content ids, a chained signature of the canvas
  draws): home ~65 canvas draws / ~29 Mpx a frame, of them the first 18.5 / ~20.5 Mpx identical to the previous
  frame; Settings 4.7 of ~119. Stage 2 (glmemo=2): those canvas draws are recorded instead of drawn and a cached
  copy of the canvas after them is drawn in their place; offscreen work and state calls run as normal; on a
  mismatch the records are replayed; a texture a record samples is copied before it is rewritten (copy on write,
  ~3 copies / ~1 Mpx a frame); shared IOSurfaces' seeds are in the signatures. Runs mc1-mc3 / md1: home
  30.5 -> 33.3 fps (3 boots), fast home ~43-44; GPU busy ~83 -> ~67 %, 0 unreplayable, tour clean (mct).
  backboardd's CPU (top core ~80 %) is the limit now.
- 2026-11-29 midnight, **points 4-5 and the CPU now**. Point 4 (GPU bus / VBIF): the Android capture has no raw
  registers (/dev/mem absent); its clocks show nothing we lack (bimc 1822 MHz under load vs our DDR 1804.8, the
  GPU's BIMC branches on), the GPU bus vote ab 4.5 / ib 7.2 GB/s goes through msm-bus (DDR rate + BIMC QoS, our
  port is in bypass), VBIF already as Linux: nothing left to set. Point 5: LRZ needs depth, CoreAnimation draws
  none; GMEM was slower (blur reads split the batches) and with UBWC no better (ub5). Profile pfm1 (sweetprof,
  home swipes, glmemo on): QuartzCore 22 %, libOSMesa 21 %, libtopaz-gl 16 % (surface_changed / lv_sum_run 13 %,
  memo 1 %), kernel 21 % (8 % at ml_set_interrupts_enabled = time with interrupts off, caller unknown).
  glsumstat (ss1): ~200 ms of sums a second on the home screen for 0-4 changes (all writes that left the seed
  alone). Checking quiet surfaces every 4th frame instead of 2nd (glquiet, removed): +1 fps at most.
- 2026-11-30, **invisible tab-bar icons (user report: Phone app, unselected tabs on the translucent bar)**: CA draws
  vibrant layers with its function 45 "vcm" (a colour matrix over what is behind); eagl's program for it reads
  the backdrop through framebuffer fetch, which the A512 lacks (glfetch=0 everywhere), so the group was drawn as
  a plain picture: a light glyph on a light bar. userland/gpu/patch_vibrantcopy.py: for a vcm draw boxed to a
  small part (scissor on, at most a quarter of the viewport) eagl copies the box behind it (glBlitFramebuffer)
  and a program applies the matrix to the copy. Full-screen vcm (the lock screen's poster gradient over black)
  stays as before - with the copy it turned black. Runs vc4/vc5 (userland 46325187226): tab icons grey and
  visible, lock screen red gradient with a light vibrant clock (box 202,261-921,674 through the copy).
  glvcopy=0: old behaviour; glvcopy=2: every vcm through a copy (diagnostic).
  **2026-12-04 update (kx93-kx99, user reports of black/navy boxes and the red-black poster):** the full-screen
  lock-screen vcm layer is the MASK of the toning (opaque red at the top, clear at the bottom); what it tones is
  the wallpaper behind it. Drawn as the picture, the mask's own colour was shown: the red-black "poster" before
  the wallpaper is loaded and a red veil over it after; partial status-bar redraws (box 64x32 to 544x256) took
  the copy and gave black / navy boxes. Now every vcm draw goes through the copy (default; glvcopy=1 small boxes
  only, glvcopy=0 picture for all): run kx99 - wallpaper toned, vibrant clock, no boxes in lock/notif/CC/home.
  Before the wallpaper is loaded the lock screen is black (the remaining bug: the wallpaper loads late).
- 2026-11-30, **micro-freezes when apps open/close (user report)**: app-open script (Phone, Safari, Settings,
  Photos, 3 rounds; steps-ao*/st*/as1) gives 15-25 gaps of 100-400 ms per run in EVERY configuration: default
  (16K, UBWC, memo) 0.9 % late, without UBWC 1.3 %, without memo 3.9 %, 4K eight cores 3.1 % - none of the
  week's changes caused them, memo and UBWC reduce them. Ruled out: app-window copies (lv_smmu_surf=3 + a
  read-only share, removed: same gaps), ASTC decode (glastc=1: same or worse), CPU saturation (most gaps at
  30-60 % CPU, SpringBoard 40-80 % of a core and backboardd busy). Profile pfb (sweetprof=backboardd during
  app opens): QuartzCore 25 %, libOSMesa 20 %, a tight loop attributed to libsystem_dnssd+0x9ea0 12 % (most
  likely memmove of libsystem_platform next to it in the cache: the profiler's image list lacks it),
  libtopaz-gl 10 %, Espresso 6 % (attribution doubtful). Next: name that loop's callers (lr pairs), then cut
  the copies it does.
- 2026-11-30, **app-open micro-freezes: cause found and cut** (runs slw1-slw4, gw1-gw3; kernel
  run-46363275894 = 1209, userland 46361913628):
  - The loop of profile pfb is `_platform_memmove` (+ memcmp) of libsystem_platform (the profiler's image
    list lacks it; dnssd sits next to it). Callers: _mesa_readpixels 956 samples, eagl surface_changed 548,
    u_default_texture_subdata 256.
  - glslow=15000: slow glFlush (15-90 ms) and full-screen glTexImage2D (up to 150 ms). Not the GPU clock:
    fixed 647 MHz (lv_gpu_dvfs_up=0 down=0, slw2) gave the same; not the contiguous-memory hunt
    (sweetsurf_contig=0, slw3).
  - patch_longframe.py (glpace=1: `tl: long f` line per frame > 3 periods, split into gl / ca / flush /
    wait / copy-out / attach / uploads): ~45 of 51 long frames (55-100 ms) were **copy-out**: one
    1125x2436 target - the app snapshot CA renders for SpringBoard, a kernel-memory IOSurface - read
    back by glReadPixels (eagl's glFlush ends the frame), 11 MB through an uncached GPU buffer.
  - Fix: xnu 1209 (mk_gpuwinval.py) - lv_smmu_surf default 3 (kernel-memory surfaces to the GPU as they
    are, eagl mirrors such targets: the GPU blits into the surface's memory); a read lock, or any lock by
    another task, of a surface eagl named "lv-gpuw" waits for the GPU and cleans+invalidates its lines
    (lv_surf_inval=1; SpringBoard: wait 0-40 ms, cache 4 ms, outside backboardd); GPU-pool surfaces carry
    the value "lv-pool". Userland patch_gpuwrote.py: lv-gpuw on mirrored targets; patch_scanout's spare
    scanout surfaces only for lv-pool surfaces (gw2: mirrored snapshots went there - black switcher cards).
  - gw3 vs slw4: long frames 51 -> 16, copy-out frames ~45 -> 0, panel gaps >= 100 ms 21 -> 13; switcher
    cards right. Bench gwc: slow home 43.6, Settings 60.0 (gwb 52.0 was a busy boot: ReportCrash, widget
    check-in timeouts; "fast home" is bimodal ~35 / ~45 by measured seconds on every build).
  - Known-good: kernel run-46363275894 (1209) + userland 46361913628. Tried and removed: GPU copy at
    attach (patch_attachblit, LEFTOVERS). Left: a few long GL frames (attach uploads of other surfaces
    ~10 MB, program links up to 400 ms).
- 2026-11-30 evening, **backboardd on the default (mixed) build, home screen** (kernel run-46448661143 /
  run-46455855982 = 1216, userland 46361913628+): profile pg1 (sweetprof): QuartzCore 24 %, libOSMesa 22 %,
  libtopaz-gl 10 %, kernel 22 %. The kernel's top pc (7.6 % of all samples) at
  ml_set_interrupts_enabled_with_debug+0x114 is **not backboardd's time**: xnu 1216 (mk_profkcaller.py, "k lr" /
  "k lr2" tables) shows it comes one frame up from Call_continuation - a CPU waking from idle into a backboardd
  thread with interrupts off, the sampling IPI delivered there. Not a lever.
  Surface sums (glsumstat): ~150 ms of backboardd a second (own small 24, own big 70-88, wrapped 30 + 16 ms).
  glsumoff=1 (seed only, diagnostic): slow home 43.2 / 45.6 vs 41.9 / 42.8. glsumwho=1 (patch_sumwho.py) in a
  home bench (sw2) and the app-open script (sw3): no surface changed without its seed moving (every "change"
  was a first look) -> patch_sumevery.py: a surface with an unmoved seed is added up every 30th frame
  (glsumevery=N, 1 = as before, 0 = never).
  Result (kernel run-46455855982, userland 46466561237): slow home se1 / se3 43.7 / 44.4 fps vs glsumevery=1
  se2 / se4 41.5 / 40.7 (+3 fps); app-open script se5 / se6: long frames 35 / 29, late 388 / 177 of 12859 / 14188
  (within the spread of earlier runs, 16-41), switcher cards right. Known-good: kernel run-46455855982 +
  userland 46466561237.
- 2026-11-30 night, **Mesa built with LTO + -mcpu=cortex-a73** (.github/workflows/userland.yml edits
  mk-mesa-mac.sh's meson line; userland 46475162252). Full profile pg3 (sweetprof_full=1) first: Mesa's 22 % is
  state handling spread thin (st_prepare_draw atoms 310 samples, fd5_program_emit 163, draw_impl, use_program,
  fd_submit_append_bo ...), "Espresso" 6 % is really libsystem_malloc (szone/nanov2/tiny free lists; the
  profiler's image list lacks it, as libsystem_platform's memmove shows as dnssd), fd_submit_sp_destroy ->
  slab_destroy_child + free on every submit (~1 %). Bench (kernel run-46455855982), LTO vs userland 46466561237:
  slow home 41.2 / 47.6 vs 36.6 / 44.8, fast home 40.2 / 48.5 vs 38.9 / 37.9; app-open lt5: long frames 18,
  late 169 of 14752, render > 50 ms windows 14 (base runs 23-27), no GPU hang, switcher cards right.
  Known-good: kernel run-46455855982 + userland 46475162252.
- 2026-11-30 night, **Mesa glthread again**: the cz3 crash loop was OSMesa leaving the frontend screen's
  set_background_context NULL (glthread_thread_initialization -> st_set_background_context -> pc 0, run gt1).
  With a no-op one (osmesa-background.patch) glthread came up ("osmesa: glthread on", gt2) but the home screen
  fell to 29.3 / 27.0 fps: eagl and CA query GL state often and every query waits for the glthread queue; the
  driver already has its own thread (threaded context). Removed (LEFTOVERS).
- 2026-11-30 night, **repeated offscreen passes? no** (glmemopass=1, runs mp1 / mp2, userland 46490196274 /
  46492796095): home swipes make ~1500 offscreen passes a second (~35 a frame, ~2 draws each: CA's groups and
  blur). A pass that leaves its target with the content id it had before: ~2 %; one whose result equals a
  picture any pass of the last frame made (CA's pool rotates targets): ~11 %, ~3 % of the pixels. The offscreen
  pictures really change every frame while content moves; caching them is not worth it. Measuring patch removed.
- 2026-11-30 late night, **GMEM only for big batches** (userland freedreno-lvgmemsel.patch, env FD_LV_GMEM=DRAWS,KPX;
  Mesa's own choice tiles every cleared batch or > 5 draws, which made home slower before): with 6 draws / 2.5 Mpx
  ~90 canvas batches a second went to tiles: slow home 46.5 / 45.2 / 39.0 vs 44.1 / 43.9 sysmem - no gain; the
  canvas is drawn in many small batches (CA's backdrop reads split it), so tiles pay their load / store each time.
  Removed (LEFTOVERS).
- 2026-11-30 night, **iPhone XR canvas (828x1792 @2x) for fps**: xnu 1217 (mk_canvasadt.py: the canvas comes from
  the ADT's disp0 canvas-width / -height, a smaller canvas only shown scaled up by QSEED3), eagl patch_xr.py (a
  display target is >= 800x1700), tools/adtxr.py (canvas + /product artwork-device-subtype 1792, scale 2).
  Runs xr2 / xr3 (kernel run-46515349958, userland 46515355266): presented 828x1792, GPU 42 % busy and 8 Mpx a
  frame (X: ~90 %, 18 Mpx), but UIKit shows the red rdar:45025538 bar, no wallpaper and a broken home layout -
  also after the MobileGestalt cache was rebuilt (lv_mgreset=1, xr3). UIKit has no screen class for 414x896
  points @2x on an iPhone10,3: a working XR canvas needs the XR's identity (iPhone11,8), not tried. Back on the
  X canvas with lv_mgreset=1 (xb1): home 44.3 fps, layout right. 1217 / patch_xr change nothing on the X canvas.
- 2026-12-01, **what limits the home screen: memory, not CPU compute** (kernel run-46515349958 / run-46537612547,
  userland 46475162252, slow home fps, two boots each):
  | setting | slow home |
  |---|---|
  | Gold 2208 MHz (lv_gold_l=115) | 45.3 / 42.3 |
  | Gold 1997 MHz (104, -10 %) | 43.8 / 44.8 |
  | Gold 1805 MHz (94, -18 %) | 41.0 / 44.8 |
  | no memory load (lv_memhog=0) | 41.7 / 44.2 |
  | 4 Silver threads copying 16 MB buffers (lv_memhog=4, ~730 MB/s each) | 15.9 / 26.3 |
  CA's display thread shows 100 % of a core, but its fps does not follow the CPU clock: it waits on memory
  (layer-tree pointer chasing, Mesa state) as the GPU does (~800 ns a request). Memory traffic from elsewhere costs
  40-60 %. Levers therefore = less memory traffic per frame: the canvas -> display copy-out (~22 MB a frame, ~1 GB/s;
  the MDP could scan a UBWC canvas directly), display fetch, CA's offscreen passes. xnu 1218 (mk_memhog.py,
  lv_memhog=N, default 0) stays as the tool for such tests. Contiguous-memory scans (vm_page_find_contiguous,
  ~850 MB walked, found 0): 4-8 in a 45 s bench, not the cause.
- 2026-12-01, **canvas drawn straight into the scanout surfaces (no copy-out) - no gain, removed.** eagl glscan=2:
  the canvas took turns among the four scanout surfaces (every display framebuffer re-pointed each frame), the
  last frame copied in only when the frame's first draw did not cover the screen (glmemo's base-free test: 82 %
  of frames, home 100 %, needed no copy); glscan=3: the same with UBWC scanout surfaces (Mesa imported the
  IOSurface memory with DRM_FORMAT_MOD_QCOM_COMPRESSED, xnu 1219 had VIG0 fetch MDSS RGBA8888_UBWC: meta at
  SRC2, bitstream at SRC0, FORMAT bit 31, OP_MODE bit 0, FETCH_CONFIG 0x87 | hbb 2 << 18, unpack 0x03010002 -
  the panel showed it, one UBWC error status 0xff0001 in a run; xnu 1220 + an eagl thread made lv:shot's linear
  copy through a shared GL context). Kernel run-46549151617, userland 46551375777, runs sd1/sb*/ss*:
  slow home glscan=2 43.1 / 41.8 / 41.9 (base 41.7-44.2), glscan=3 37.4 / 37.8 / 38.3 / 37.3; fast home equal
  (~43-45, noisy). Mpx/frame 15 (glscan=2) and 22-28 (glscan=3) vs 18.5-19.6. FD_LV_STAT (ss2/ss3): the same
  GPU work a second (~1600 shared batches, 14-17 GB per 2 s, GPU 92 %), glscan=3 ~9 % more bytes a frame.
  So the copy-out is not what bounds the home screen: without it and without UBWC on the canvas (glscan=2) fps
  stay; drawing UBWC into imported pool memory is slower than into Mesa's own buffers (cause not found -
  pool memory attributes for the GPU are a candidate for a separate look). Details in LEFTOVERS.md.
- 2026-12-01, **GPU work of a slow home frame (GL trace tr3) and the offscreen wallpaper group - no gain.** A display
  frame (~11 flushes): wallpaper prefix (256x1 gradient twice, three wallpaper images, an offscreen group
  1082x1226 of 4 draws ~5 Mpx composited by one canvas draw), the dock / search / widget materials (copy of the
  canvas behind, small blur, back), icons 180x180. CoreAnimation takes the group's texture from its pool (237, 240,
  236, 230, 170 - textures that hold cached icon pages at other times). glmemo_group (recording the prefix's
  offscreen passes, drawing them only when read) never saved work: records materialised about once a frame,
  Mpx/frame up (22.8 vs 18.2), slow home 42.4 vs 43.2 (LEFTOVERS). Also checked: the GPU's SMMU maps every
  buffer (pool and Mesa's own) Normal non-cacheable alike - no attribute difference to exploit.
- 2026-12-01, **what does not bound the slow home screen (43-45 fps), measured**: GPU SMMU (gpu_identity=1 with an 8-core
  2.81g ADT, run id1: 43.4), the UCHE invalidate + WFI at each of ~50 batches a frame (FD_LV_UCHE=0, uc0/uc0b: 39.x, stale
  garbage), shader precision (glprecision=0, pr0: 43.3), the canvas copy-out (glscan=2), the wallpaper offscreen group
  (glmemo_group), the a5xx init (UCHE trap / write-through base, cache ways, VBIF QoS already as Linux a5xx_hw_init).
  Kernel present waits 12-19 ms a frame for the GPU (SWEET FPS "GPU waited"), GPU busy ~90 %: the frame is GPU time.
  Estimate: ~18 Mpx a frame x ~12 bytes (blend read + write + texture) ~ 200 MB x 43 fps ~ 9 GB/s, near what LPDDR4 at
  1804.8 MHz gives - the DDR bandwidth itself; at 21 fps (2026-11-28) DDR 1017 vs 1804 made no difference, at 43 it may.
  Next candidates: fewer bytes a pixel (blended full-screen canvas draws: programs 5/3 with 1125x2436 textures), DDR
  1017 vs 1804 again at today's fps to confirm the bandwidth bound.
- 2026-12-01, **the home screen is DDR-bandwidth bound; uploads keep UBWC: +15-20 %.** DDR at 1017.6 MHz (run dd1):
  slow home 28.5 fps vs ~44 at 1804.8 (-35 %); a vote of 1958.4 MHz (dd2) gives the same as 1804.8 (the RPM's top).
  So: fewer bytes. Images CoreAnimation uploads (wallpaper parts, icons) were created UBWC-eligible but their first
  CPU upload took UBWC off for good (freedreno-a5xx-ubwc.patch: uncompress on every CPU map). New
  userland/mesa/freedreno-a5xx-ubwcupload.patch: a write-only map keeps UBWC - the tiled staging path writes a linear
  staging texture and the 3D blitter copies it in, compressed (FD_A5XX_UBWC_UPLOAD=0: as before).
  Userland 46578959783, kernel run-46537612547: slow home 51.2 / 53.3 fps vs 46.1 (same build, =0), fast home
  46.5 / 51.9 vs 38.9, Settings 59.4-60; GPU busy 73-75 % (was ~90), GPU 60-66 C (was ~70). Tour uut: home, App
  Library blur, switcher cards, apps right. App-open script ao1b vs ao0b: late 8.1 % vs 9.2 % of smooth frames,
  slow seconds 33.9 vs 30.2 fps, worst gap 118 vs 159 ms. Known-good: kernel run-46537612547 + userland 46578959783.
  Refined (userland 46585859234): UBWC kept only for images >= 128x128 uploaded fewer than 4 times (small / often
  refilled ones linear as before). up3 / up4: slow home 54.8 / 55.6, fast 45.5 / 49.3. FD_LV_STAT: 94-96 % of the
  bytes GPU-written go to own (UBWC) targets. Bank bit 14 (FD_A5XX_HBB=1 + lv_gpu_hbb=1, hb1): no change (removed).
  Known-good: kernel run-46537612547 + userland 46585859234.
- 2026-12-01, **after UBWC uploads**: slow home swipes run at 55-61 frames a second (near the 60 Hz cap; misses when a
  swap comes 10+ ms after the tick and the GPU still has ~5-9 ms). Blur scenes are the slow ones now: App Library,
  switcher, Notification / Control Center ~30-45 fps (scenes sc1-sc3, noisy). Tried and removed: UBWC scanout (second
  try), reading the A73/A53 prefetch registers (hung the phone), GPU zeroing of empty textures (glzero=2). Next: a
  reliable bench for the blur scenes (bench.py style, fixed swipes, several runs), then their GPU work per frame.
- 2026-12-01, **blur scenes bench** (tools/bench.py --blur: App Library list drags, then app-switcher card drags,
  2 s slow drags x6 each): kernel run-46537612547 + userland 46585859234, runs bl1/bl0/bw1/bg94: App Library 37-44 fps,
  switcher 31-33 fps; FD_A5XX_UBWC_UPLOAD=0 the same (no effect there). Switcher: GPU busy ~55 %, backboardd's frame
  ~4.5 ms, every late frame "start" (glpace): the swap comes ~13 ms after the tick and the GPU needs ~15 ms more -
  ~17.7 ms of GPU a frame, just over a period, so each frame takes two (30 fps) and the GPU idles in between. Gold
  -18 %: switcher -5 %. Lever: the switcher's GPU work under 16.7 ms (its frame is not traced yet - gltrace_at=58
  caught the App Library: a static 1127x2438 blurred backdrop drawn each frame, no per-frame re-blur). The empty
  Settings card in the switcher (when Settings was not opened this boot) is there without the UBWC uploads too.
- 2026-12-01, **app switcher frame (GL trace swt1, 100 s of card drags)**: per card a 9-slice shadow (program 55, 142x142
  alpha texture, 54 indices), the snapshot (787x1705 BGRA, CPU-refilled copy of SpringBoard's IOSurface, so UBWC with the
  upload patch) in four programs (45 / 95 / 51 / 53), a blurred header backdrop (fb 287x615); the background is a
  281x609 blurred picture scaled up. Nothing redundant that could go without changing the picture (the shadow's centre
  under an opaque card would, but cards fade when swiped). Tried: a compressed copy of shown surfaces (glscopy, never
  applied - the snapshots are not shared), GMEM with UBWC (broken). To aim better a per-pass GPU time is needed (timer
  queries read 0 ns, LEFTOVERS) - the next tooling step.
- 2026-12-01, **pricing the switcher's passes** (userland/gpu/patch_ablate.py, glablate=P,... diagnostic: a program's
  draws left out; long switcher drags, scratchpad swtrace.ps1): base 31.9 fps / GPU 50 %; without the card shadows
  (program 55) 35.7; without three card passes (45/51/53) 37.2; without the header blurs (85) 36.7 - each 12-17 %,
  the GPU ~44-50 % busy in all: the cost is spread, no single pass to fix. Program numbers were the same in two boots
  except 95 -> 93. glmidflush (the GPU fed every N draws) did not hold up on the bench (LEFTOVERS).
  Switcher pacing (bp1, glframes): display-frame intervals half ~16-20 ms (one period), half ~30-34 ms (two) - each
  frame barely misses the period; SpringBoard ~0.3 core (sweetprof, psb), backboardd ~4.5 ms of GL a frame, GPU ~50 %:
  the frame's latency (commit + CA + GPU in series), not any one load, sets the 30-ish fps. Any cut in a frame's GPU
  or CPU time lifts it (the ablations: 12-17 % each).
  Ruled out for the switcher's pacing: GL stalls in backboardd (eagl's frame ~4.5 ms incl. OSMesaFlushSync, gpu-wait
  max ~4 ms), the synthetic touch rate (lv:swipe steps every 8 ms = 125 Hz), sweetfb_hz (only the CPU copy path).
  CoreAnimation gets no presentation feedback from our IOMobileFramebuffer (only vsync notifications, "presented" =
  the tick) - what makes it start every other tick is open; the next step is a timeline of SpringBoard commits vs
  backboardd frames vs ticks.
- 2026-12-01, **backboardd in the switcher, with kernel symbols** (CI artifact xnu-kernel-sym: the unstripped kernel;
  run pbs, sweetprof=backboardd): 5071 samples, kernel 35 %. QuartzCore 20 %, Mesa 11 %, malloc 6.5 % (nano already on,
  patch_bbdnano), objc / CF / dispatch ~12 %. Kernel: 597 samples at ml_set_interrupts_enabled (time with interrupts
  off - context switches and wakeups: Call_continuation, workq priority, waitq wakeups, kevent), the rest thin over mach
  messages, kevents, zalloc, GPU submit, ccdigest (code-signing page hashes) ~1 %, uart_putc (serial=0 changed
  nothing). backboardd's render thread ~16 ms of CPU a frame in the switcher: it, not the GPU, keeps frames at two
  periods; SpringBoard ~0.3 core. Tried: on-disk shader cache (no fewer compile stalls), serial=0.
- 2026-12-01, **the idle path held the blur scenes: no cache flush before WFI (xnu 1219) - big gain.** wfi=0 (no WFI,
  run wf0) gave App Library 52.5 and switcher 44-47 fps (vs ~40 / 31-33) at +300 mA: the work was waiting on the idle
  path, not on any load (every frame hands work between threads on several cores). The L2 SAWs' SPM_CTL is 0 (no
  hardware low-power sequence), so WFI is plain clock gating - but cpu_idle() calls platform_cache_idle_enter(),
  which without __ARM_COHERENT_IO__ (our SWEET board config) is FlushPoU_Dcache(): the whole L1 data cache cleaned
  and invalidated by set/way at every idle entry. xnu/src/mk_idleflush.py (patch 1219): lv_idle_flush=0 by default
  (WFI keeps the caches; 1 = as before). Kernel run-46647655296 + userland 46585859234:
  | scene | before | 1219 |
  |---|---|---|
  | App Library drags | 37-44 | 50.6 / 50.8 |
  | app switcher drags | 31-33 | 52.4 / 53.2 |
  | slow home | 53-56 | 57.5 |
  | fast home | 46-52 | 56.9 |
  | Settings | 60 | 60 |
  Current lower (switcher 407-419 mA vs ~440, Settings 266 vs ~420). App-open script nfo: slow seconds 2 at 43 fps
  (before 11-15 at 30-34); tour nft (2 rounds): 0 GPU hangs, pictures right; modem / audio / BT / Wi-Fi as before.
  Known-good: kernel run-46647655296 + userland 46585859234.
- 2026-12-01, **after 1219, the list of follow-ups**: (1) re-tests - 25 daemons on Silver: App Library 57.3-57.6 fps
  (vs 46-51), home 58.2, less current on the home screen, but app opens' worst gap 341-382 vs 177-292 ms: kept 7
  (lv_mix_tset=0x1ffffff is the switch); glmidflush noise, glscan=2 worse (LEFTOVERS). (2) other cache maintenance in
  hot paths: none global left (TopazAdreno kick() cleans the whole 32 KB ring per submission - a few us, left).
  (3) wake latency: wfi=0 on 1219 is worse (switcher 45-46 vs 52-53): no idle polling needed. (6) idle home screen,
  display on (scratchpad idlecur.ps1): 45 vs 38 mA (charging offset, noise), CPU 23 vs 34 % - no regression.
- 2026-12-01, **app-open stalls: arena IOSurfaces now go to the GPU as they are (xnu 1220, lv_smmu_arena=1 default).**
  glsharewhy=400 (run sw1) listed every IOSurface eagl copied by CPU at attach: behind the SMMU surfaceBuffer() only
  took kernel memory that was an IOBufferMemoryDescriptor with 64 rows past the picture; surfaces from the contiguous
  arena (BGRA, 64-byte rows, >= 64 KB: full-screen app windows 1125x2436 bpr 4608 among them) are a sub-descriptor of
  the arena and were refused ("library"), so each change was a ~11 MB CPU copy. xnu/src/mk_smmuarena.py accepts them
  (the arena part already has the 64 rows). App-open script (scratchpad appopen.ps1, 4 apps x3): copies 659 -> 430,
  bpr 4608 copies 7 -> 0, slow seconds 29 -> 8, render max 264 -> 135 ms, late frames 555 -> 150; switcher cards and
  apps render right. Blur bench (low battery): App Library 47-51, switcher 50 (as before). Still copied: surfaces
  whose rows the client set unaligned (bpr 4500/4512/4544, 225x225 bpr 900): the A5xx needs 64-byte texture pitch.
- 2026-12-01, bench.py --panels: Notification Center (the lock-screen look, red wallpaper) and Control Center (over the
  home screen, blue) each pulled open slowly 3x from the top edge, closed from the bottom edge. Kernel 1220 (run sapb):
  Notification Center 39.9, Control Center 56.2 fps. (An earlier run pn0 opened Spotlight inside Notification Center
  and Control Center over it: not comparable.) Spotlight's Siri suggestions show a name only under App Store: Tips,
  Reminders and Mail are not installed on this image, not a drawing fault (the same label path draws App Store's).
- 2026-12-01, sustained load on xnu 1220 (scratchpad sustain.ps1: app-switcher card drags, 3.5 min): 56.2-57.7 fps every
  30 s, GPU 49-57 C - no thermal throttling. Remaining app-open copies are surfaces whose rows the client set unaligned
  (225x225 bpr 900, 1125x2436 bpr 4500/4512); taking 64-byte rows in Mesa (freedreno-lvpitch64) showed no gain (LEFTOVERS).
- 2026-12-01, more searches on xnu 1220 (no change kept):
  - Notification Center pull (scratchpad nctrace.ps1, 12 slow pulls): ~38 fps, GPU waited 13-19 ms a frame, 48 Mpx/frame
    (home 26): blur passes of the home screen behind the cover sheet. A traced frame had four full-screen opaque
    program-3 draws each overwritten by the next; glablate=3: 38.8 vs 38.2 fps - rare or cheap, not the cost.
  - GPU init vs Linux a5xx_hw_init (A512 branches): VBIF QoS / GATE_OFF_WRREQ, CP MEQ/MERCIU/ROQ, PC_DBG_ECO
    (0x200/0x200 is A512's), UCHE ways, AHB, hbb, HWCG - all as Linux. Nothing to gain there.
  - App-open profile of backboardd (sweetprof, run pf1, 16384 samples): QuartzCore 28 % (CA::Render::Updater
    prepare_sublayer / prepare_layer), Mesa 23 % (texture uploads u_default_texture_subdata, draw_impl, st_prepare_draw,
    fd_submit_append_bo), our libtopaz-gl 8 % (surface sums ~2.6 %, memo_draw), libsystem_malloc ~6 % (the "Espresso"
    and "libsystem_dnssd" image names in SPF lines are wrong: their pcs are past those images - malloc, memmove/memset),
    kernel 23 % (interrupts-off stretches, dcache clean/flush ~2 %, buffer zeroing, serial console ~1 %). A flat profile:
    no single lever left on the CPU side.
- 2026-12-01, GMEM once more (details in LEFTOVERS): the glgmem=1 hang is the tile restore (mem->gmem blit); GMEM only
  for batches without a restore runs clean but gives nothing (almost every CoreAnimation batch restores). sysmem stays.
  xnu 1221 (kept, diagnostic): GPU hang dumps print the IB behind the SMMU; scratchpad pm4dec.py decodes them.
- 2026-12-01, DDR scaling estimate (idle home screen, kernel run-46706647642): CX (PM660L S3) set point stays 848 mV at
  DDR 1804.8 / 1017.6 / 547.2 MHz and without our GPU CX vote - something else (modem / RPM) holds CX. memcpy 4756 /
  2907 / 1442 MB/s. Battery current with USB attached does not show power (USB feeds the system). A DDR governor
  would save only the DDR clock's own power, unmeasurable on the cable: postponed.
- 2026-12-01, four more checks (kernel run-46706647642, userland 46585859234), nothing kept:
  1. CPU/GPU overlap: CoreAnimation alternates two display surfaces (lv_swaplog: ids 2 and 4), the presenter queue
     holds two swaps. sweetfb_nohold=1 (frames never marked in use): Notification Center 38.7 / 38.6 vs 35.2 / 38.9,
     Control Center the same - the hold does not pace it. In Notification Center backboardd runs 135-153 % CPU (CA
     render + Mesa thread), SpringBoard 50-73 %, GPU ~80 %: both sides busy, no wait to remove.
  2. Blur resolution: CoreAnimation blurs in small targets too (App Library frame: 72x31, 1082x1226); the scale is
     UIKit/CA's own choice as on an iPhone - no sign of a wrong size without a reference trace.
  3. fp16: Mesa already lowers mediump for a5xx fragment shaders. FD_MESA_DEBUG=nofp16: App Library 55.1 / 57.2,
     then 47.3 / 48.8 vs 50.1 / 50.7 without - noise (+-4 fps), no effect either way.
  4. App-open copies of client-aligned surfaces (bpr 4500/4512) cost ~3-6 ms each; the worst gaps (~345 ms) are frames
     that start late (the app / SpringBoard commit late), not rendering (max ~135 ms): an async copy would not help.
- 2026-12-02, **black boxes on the lock screen (battery icon, date/clock widget) - cache coherency, fixed (xnu 1224 +
  1225).** User photos/video: straight-edged black boxes in the shapes of status-bar items and widgets, flickering,
  right after boot. Not in any USB screenshot (16 in a row clean), so not in what the GPU drew at the time read.
  lv_idle_flush=1: gone; lv_smmu_arena=0: gone -> since xnu 1220 the GPU uses arena IOSurfaces (cached memory) as
  they are, and xnu 1219 no longer cleaned every cache at each idle entry. 1224 (mk_zeroflush.py, lv_surf_zflush):
  a new surface's bzero'd lines are cleaned + invalidated at creation, so they cannot be evicted later over what
  the GPU drew. 1225 (mk_unlockclean.py, lv_surf_wclean): a write unlock cleans a CPU-drawn surface's lines to
  memory (not for surfaces the GPU draws into, where a CPU's lines can be older than the GPU's pixels; a first try
  that cleaned all of them coincided with a lock screen that never came, run wc1). Cost: ~1 ms per CPU-drawn unlock (17 in 10 s on the blur
  bench), blur bench App Library 54-58 / switcher 52-53 (as before). User: no box after 1224 at boot; the brief
  flashes at unlock and at "searching" (CPU-drawn layers) are what 1225 is for - to be confirmed by eye.
- 2026-12-02, open: a dark navy box (the network indicator's dots on what looks like the home screen's blue) behind the
  lock screen's network indicator, in the GL frame (screenshots nb4, nc5: scratchpad catchnet.ps1 counts R<60 pixels in
  x 900-1000, y 55-100), only in the first frame after the screen wakes (gone 1 s later), ~1 boot in 5. Not the vcm
  copy (glvcwhy silent), not the 1224/1225 cache paths (a wider unlock clean, 1228, did not remove it), no surface
  changed without its seed (glsumwho). Next step when picked up: a GL trace of that first frame after wake.
- 2026-12-05, where the home-swipe time goes (userland 47518062618 / 47525462198, kernels run-47397565323 /
  run-47525462047, no gllog), nothing changed by it:
  1. CPU placement does not move fps. Seconds with the GPU busy at 647 MHz, two boots each: default 57.7 / 58.8 fps
     (late frames 13.1 / 10.0 %), every background task on Silver (lv_mix_tasks=* lv_mix_tset=0) 58.4 / 57.6 (11.5 /
     11.8 %), lv_em=2 58.5 / 57.2 (10.1 / 14.3 %). The default stays. The bench's 55-56 average is its first seconds
     after the unlock; steady swipes are 57-59 with the GPU 83-89 % busy.
  2. backboardd's ~130 % of a core is flat (sweetprof during the swipes): Mesa 29 %, QuartzCore 21 % (the layer
     tree), kernel 15 %, libtopaz-gl 11 % - no single function to remove. duetexpertd (+ coreduetd, biomed) holds
     ~80 % of a core even two minutes after boot: an idle-power item, not fps.
  3. One home frame (gltrace, widget page): the wallpaper's start - a full-screen gradient 2.74 Mpx, 1.26 Mpx, a
     group drawn into a 1082x1226 texture of CoreAnimation's own (a clear and two blended 1.27 Mpx layers) and laid
     over the canvas, 2.22 and 1.53 Mpx more - then a 1125x300 strip, the widget, the dock and the blur chain. The
     frame cache (glmemo=2) left out the canvas draws of that start but still made the group every frame, for a
     picture the cache already holds. A try to put those draws off (glmemolazy, userland 47527795520) never fired on
     the phone (put off 0): the group is drawn with CoreAnimation's functions through eagl's own programs (program
     0), which the cache cannot record. Removed; the fps gaps between its boots (slow home 46-48 vs 54-56) were
     boot to boot - tpreq per frame ~1.4x on those boots with the same instructions run (see the heavy GPU mode).
  4. The bench's "Mpx/frame" is the cache's count of what CoreAnimation asked for, before anything is left out -
     not what the GPU drew.

## Rounded layers over a backdrop: black corners (2026-12-08, userland 47936736612)
- Long-press menu (and any rounded layer that CoreAnimation cuts out of the target) had black corners outside
  its rounded shape. CoreAnimation draws the layer square, copies what is behind the corners into a scratch
  texture, cuts the corners out (blend GL_ZERO, GL_SRC_ALPHA with the corner mask) and adds the copy back
  (blend GL_ONE, GL_ONE) times one minus the mask. Its OpenGL ES shader for that last draw clamps the mask's
  coordinates with `coord_arg`, which it never declares: the shader did not compile, the draw drew nothing.
- userland/gpu/patch_coordarg.py declares `uniform highp vec4 coord_arg` for such shaders (zero = no clamp);
  glcoordarg=0: as before. Run lp17: corners show the blurred background.
- Found with patch_pixeltrace.py (gltrace_pixel / gltrace_punch, diagnostic).

## App Library tiles: grey, and gone while the page moves (2026-12-08, userland 47952625429)
- The App Library's group tiles were grey (darker and duller than the page), flashed light once after an app
  was closed, and vanished (plates, not icons) during a light swipe up or down. Each plate is a "vcm" layer
  (vibrantColorMatrix over what is behind). Its matrix gives a light colour with an opacity of its own
  (a' = .83 - .83 luma: a veil that lightens dark backgrounds and leaves light ones), 255,248,220 at .445
  over the page. eagl wrote that premultiplied colour instead of what was behind (114,110,98: grey on the
  opaque display). userland/gpu/patch_vcmover.py lays it over what is behind (s + behind * (1 - s.a)):
  196,172,140, as the folderLight recipe and the one light frame (CoreAnimation's own program) say. Matrices
  that keep the opacity (lock screen, status bar, tab bars) give the same as before. glvcmover=0: as before.
- While the page moves, CoreAnimation draws the whole page (plates and icons) into one group (1125 x 2128)
  and lays it with the feather blur under the search field; in the group the plates' vcm is over nothing.
  eagl's answer (coverage in the group, matrix at the lay) needs framebuffer fetch, which the a5xx lacks.
  userland/gpu/patch_groupside.py: with no fetch, a vcm draw into a group also draws its coverage into a
  texture beside the group, where the group holds nothing, and an img/cim lay of that group draws the plates
  first (the matrix over a copy of what is behind, by the coverage times the lay's colour), then the group.
  glgroupside=0: as before. Run sc5: the tile pixel is the plate in every frame of the swipes.
- Leftover: a group with plates laid by function 13 (program 46, seen once per run, a transition) is drawn
  without them, as before; enabling CoreAnimation's disabled vertex arrays for it crashed Mesa (run vc2), so
  our draws leave the arrays as they are.

## Unlock swipe: a 0.43 s stall at every unlock (2026-12-10, userland 48473269357)

- User: a short freeze in the middle of the unlock swipe. Reproduced every time (runs bc1210a, ul1210a-c; kernel
  run-48465760142, userland 47952625429; lock by lv:power, wake, `swipe 540 2200 540 900 900`): the swipe's second
  has 21-25 frames and one gap of 410-465 ms. With glpace=1 glslow=30000 glsnaplog=1: one backboardd frame of
  ~420 ms, all of it in two `glCompressedTexImage2D` 0x93b0 (ASTC 4x4) 1125 x 2436, 2.75 MB, ~210 ms each -
  the wallpapers' snapshots, uploaded again at every unlock.
- Cause: since 2026-12-03 (userland/mesa/freedreno-a5xx-noastc.patch) the a5xx driver offered no ASTC and Mesa's
  state tracker decoded it to RGBA8 on the CPU. That patch rested on two things that did not hold: the purple
  switcher cards (the same day traced to ImageIO's ATX layout, METAL-PLAN) and lvmtl's self-test T19 "void-extent
  blocks read zero" - T19 made its ASTC texture from T8's 281 x 609 template, wrote one block and sampled the
  centre, a block it had never written.
- Fix: ASTC from the GPU again by default; boot-arg glhwastc=0 (eagl's patch_hwastc.py for backboardd, LVMetalGPU.m
  for LVMetal's processes) sets FD_A5XX_ASTC=0 - decoded on the CPU as before. T19 uses a 4 x 4 texture now and passes on the phone (run t19e, lv_metal_cstest=1
  sweetstderr=SpringBoard: got ff4080ff / ffffffff / fff7f2f2 as wanted; all 16 self-tests pass).
- Checked (ua1210a = CPU decode, ua1210b = glhwastc=1 of the first build, ua1210c = the default build): the
  uploads take < 45 ms (most under 30), the swipe's longest gap is 61-85 ms in four swipes (37-41 frames in that
  second: the slide itself is GPU-bound, 16 ms of GPU wait a frame, as before); screenshots of the home screen
  and of the lock screen after a part swipe are the same pixel for pixel but the clock; the switcher's cards
  whose snapshot is all void-extent blocks have the same pixels; lock screen, gallery and home of the default
  build look right.
- Seen on the way and fixed (xnu 1359, METAL-PLAN 2026-12-10): the two 846 x 1827 ASTC textures the switcher
  uploads were one flat b34db3 (0.7 0.3 0.7) - the cards behind tinted pink - because no boot since 2026-12-03
  had named the Metal driver. Known-good now: kernel run-48477920785 + userland 48477921153.

- **Settings tour 2026-12-16 (xnu 1468, userland patch_glsoft default).** Every row of Settings opened by script
  (kill Settings, home, open, tap, screenshot). Settings closed on Notifications: IconServices draws the app icons
  through CoreImage, which without a Metal device takes OpenGL ES; iOS's own EAGLContext has no driver here and
  CoreImage called glDisable through an empty table (pc 0 in CI::GLContext::init), as mediaserverd did before 1383.
  The kernel now inserts the GL loader into Preferences too (mk_glprefs.py) and the loader gives it our EAGLContext
  on softpipe (lv_gl_soft default Preferences): Notifications opens with its icons. Still waiting, all on the known
  FairPlay block (lockdownd / passd -> locationd -> fairplayd.H2): Passwords, Contacts, Reminders, Health,
  App Store, Privacy & Security, Cellular (empty page). Opening: Wi-Fi, Bluetooth, Notifications, Sounds, Focus,
  Screen Time, General, Control Centre, Display, Home Screen, Accessibility, Wallpaper (previews grey, the known
  snapshot path), Siri, Passcode, SOS, Exposure Notifications, Battery, Calendar, Phone, Messages, FaceTime, Safari,
  Translate, Photos, Game Center, Developer.
- 2026-12-20, **a GL context freed on one thread and current on another** (userland/gpu/patch_ctxref.py): eagl_enter makes a context
  current lazily, per thread; mediaanalysisd's Core Image frees its contexts on another thread than the one that drew. Mesa's
  current pointer then pointed into freed memory (crash in _mesa_update_valid_to_render_state under st_destroy_context). A context
  now counts the threads that have it current and goes when the last one lets it go.
- 2026-12-23, **a warm phone kept the GPU at 300 MHz** (xnu 1597, `mk_gpugrade.py`). thermalmonitord's GPU power target is the
  output of a control loop: once the phone is warm it comes down about 110 mW every 5 s and then stays at 1150 mW for as long as
  the phone stays warm (lower only far above its limits, where iOS also stops the camera). 1349 held the GPU at 300 MHz under
  3000 mW - a few minutes into a camera session, and 60 s after the boot of a phone that was warm already. Portrait's preview,
  the one thing here that is GPU-bound, went from 16.7 to 11.4 pictures a second; a 30 minute camera run ended that way.
  Measured first, with a limit of our own (`lv_gpu_cap=MHz`), Portrait on the desk: 647 MHz 17 pictures a second, 518 MHz 16,
  431 MHz 15, 370 MHz 14, 300 MHz 11.4, the GPU 75-80 % busy at every clock (memory-bound; the rate is quantised by the sensor's
  frames); the whole phone at the battery 2.47 W, 2.45, 2.40, 2.21 at 323 MHz. The clock's share of the GPU's power is about
  0.75 W at the top clock and full load, while the budget iOS hands out is meant for a GPU that takes several watts.
  Now the target is held against this GPU: `lv_therm_gpu_top_mw` (1200, with room for what the GPU makes memory spend) is its
  power at the top clock, a lower clock takes its share, and the fastest step that fits is the governor's top clock. Steps come
  from the gfx3d root's divider over GPU PLL0, which keeps running at twice the top clock: / 2, 2.5, 3, 3.5, 4 = 647, 518, 431,
  370, 323 MHz (one register write, no PLL relock; each step ran Portrait and the home screen without a GPU fault); under the
  last one 300 MHz from GPLL0 as before. A faster step needs 2 % of the top clock to spare. The chip's own guard (85 C) and the
  battery's still hold 300 MHz. `lv_therm_gpu_grade=0`: the old rule.
  The same 30 minute camera run (four rounds of every mode): iOS's target reaches 1150 mW in the second round, the top clock
  goes to 518 MHz and stays; Portrait 16.8, 14.7, 14.7 pictures a second (before: 16.6, 16.7, 11.4 - the Gold cap of 1113 MHz
  is what is left of the difference); battery 46 C, chip 59-62 C, PMIC 54-56 C against 46, 57-62, 53-54; no restart of the
  camera in either. A first version that scaled the old 3000 mW line ended at 300 MHz all the same (target 1150 = 38 %).
