# Plan of 2026-11-28 (user; replaces the order below until done)

After the manual test of kernel run-46125445657 + userland 46134608630: no tearing, flicker or shake,
but nothing is smooth - fps dips are visible even in Settings (bench: 60 fps on average with 1-8 late
frames nearly every second; all four Gold cores at 100 %).

S1. Audit: what iOS does with its efficiency cores (which threads, by which rule; XNU's AMP scheduler,
    what CLPC adds) - docs/CORES.md.
S2. Our Silver cores the way iOS uses E cores: part of the load moves off the Gold cores. Known: Silver
    has no 16K granule (HARDWARE.md), so this means a 4K-granule kernel.
    DONE 2026-11-29 (docs/CORES.md 4): eight cores on a 4 KiB kernel are the default (CI topaz_4k=1, ADTs with
    Silver 'E' nodes, cpus=8; xnu 1200 console, 1202 Silver 1747 MHz, 1203 UT/BG prefer E, 1205 interactive
    work never on E). vs 16K on four Gold: late frames 1.5 % vs 1.95 %, home ~-3 %, Settings ~-5 % fps.
    16K needs the *-4gold.adt files and cpus=4. User: after the home-screen list (UBWC first), look for more fps.
    2026-11-30: DEFAULT BACK TO 16K ON FOUR GOLD (user: "the best result now"). With UBWC + glmemo the home screen
    is CPU-bound and the 4K granule costs ~25 %: slow home 44.5-45.2 fps vs 32.7-34.1 (MIXED-GRANULE.md 11). CI
    topaz_4k default 0, mkadt.py Gold only unless --all8, shim/out/*.adt = the Gold-only ones (8-core copies
    *-8c.adt), cpus=4. Eight cores come back with the mixed mode (MIXED-GRANULE.md, phase A done: xnu 1206).
    Home-screen list point 1, UBWC: DONE 2026-11-29 (docs/UBWC-A5XX.md 10): home ~30.5, Settings 60 fps, default on.
    Point 2 native resolution: not pursued (GPU-PLAN). Point 3 DONE (glmemo=2, home ~33.3 fps).
    Points 4-5 checked: no lever left there (GPU-PLAN). Next: MIXED-GRANULE.md; backboardd CPU is the limit.
    2026-11-30 evening: DEFAULT = THE MIXED KERNEL (user: "set Silver with the 7"). CI topaz_mixed default 1
    (xnu 1206-1215): Gold on 16 KiB, the Silver A53s on a 4 KiB mirror of the kernel tables, kernel threads plus
    7 daemons (dasd, biomed, coreduetd, contextstored, duetexpertd, analyticsd, mobileassetd) on Silver through
    4 KiB user shadows. mkadt.py adds Silver unless --gold-only, shim/out/*.adt = the 8-core ones (Gold-only copies
    *-4gold.adt), cpus=8. Home as the 16K four-Gold kernel (no measurable gain); all 25 daemons cost 10 %
    (MIXED-GRANULE.md 13-14). Rule: more daemons on Silver only when Gold is short of CPU for work the UI does not
    wait on, one at a time, measured. Stall watchdog: lv_stall=20 for risky test boots.
S3. Core voltage and dynamic clocks for Gold + Silver (nothing has to sit at the top clock).
S4. Back to GPU + DDR: voltage first (the rail does not follow our vote: PM660L S3 852-856 mV at 300 and
    600 MHz), then the highest GPU clock that is stable, then dynamic scaling. Until then GPU DVFS is off
    by default again (xnu 1171: 2 of 13 boots hung right after a 300 -> 600 step, one not recovered).
S5. Smoothness of the whole system (late frames, not averages: SWEET FPS "late" / gaps).

S3 in steps (user 2026-11-28: S3 before S2; "also sort out the voltage that is missing for the top clock"):
 1. (done, xnu 1174) the Gold clock follows the load, 1113..2208 MHz, touch boost; rail untouched (868 mV).
 2. (done, xnu 1175, default) the rail goes down with the clock: 768 mV to 1401 MHz, 828 at 1747. Written
    as one two-byte SPMI write to PM660 S3 (the master phase). No measurable gain at idle.
 3. (done, xnu 1176, default) the stock voltage for the top clocks: 1958 MHz 885 mV, 2150 MHz 937,
    2208 MHz 948 (was 868: 80 mV under). Through 872 mV the array power mux goes MX <-> APC (0x179d0010 =
    2 / 0, wait 0x179d0018 & 0x1f == 3 / 0); the top step also needs mem-acc level 3 (0x179d1370 = 1,
    msm8998's registers; without it 948 mV corrupted the cores' work). Three boots clean.
 4. Silver, when the cores exist (S2).
S4 state 2026-11-29 (GPU-PLAN 2026-11-28 22:10 .. 2026-11-29 00:45): the GPU sits on CX (no rail of its
own); the chip's bin (0x87) ends at 647 MHz; clocks above 300 MHz come from GPU PLL0 now (xnu 1177) and
the governor steps 300 <-> 588 MHz between two running sources by default (seven boots, no stop; home
~25 fps). Open: 647 MHz stops within 20 s - CX stays 848-852 mV whatever level we vote (the RPM does act
on other regulator requests of ours), and PM660L S4, named with S3 as VDD_CX in the stock DT, is off.
647 MHz result (2026-11-29, GPU-PLAN): not reachable now. The RPM owns both CX phases (S4 stays off even
with "ma 8000") and gives CX at most 848 mV; the chip's GFX fuses ask 870 mV at 588 and 925 at 647. At
848 mV the GPU holds 620 MHz (full bench, no gain over 300 <-> 588) and stops at 635 and 647. Clock
gating (less current) still hangs even with KGSL's sequence (1178, removed). Default stays 300 <-> 588.
**Then solved (2026-11-29 evening):** clock gating by block (xnu 1178, gpu_hwcg_mask) showed the hang
needs TP gated together with SP / UCHE; gating every group but TP (0x7fd) runs clean and lets the GPU
hold 635 / 647 MHz on the same 848 mV. xnu 1179: governor 300 <-> 647 MHz with that gating by default
(kernel run-46178104383, 6 boots without a hang). S4 GPU top clock done.

For S4, found on the way (stock DT, cpr4-ctrl@05061000 "gfx"): GPU corners 160 / 266 / 370 / 465 / 588 /
647 / 750 MHz with CX levels 0x40 0x40 0x80 0xc0 0x100 0x140 0x180, ceilings 585..1070 mV, and a
**gfx mem-acc bit** (0x01fcf004 bit 0: 1 up to 370 MHz, 0 from 465 MHz) that we never switch - a
candidate for the hangs after 300 -> 600 MHz steps.

State 2026-11-28 15:45 (docs/CORES.md, GPU-PLAN.md): S1 done. Measured for S2: with the background quiet
the late frames in Settings stay (4-8 %), so E cores would help the minute after boot (extensions killed
on check-in timeouts, the wallpaper late) rather than steady scrolling; Gold 2208 MHz halves the late
frames (S3). Done for S5: xnu 1172 (no contiguous hunt per IOSurface), 1173 (vsync tick from the panel).
Open for S5: the 4-5 % floor (who is late: application or backboardd), the panel-native resolution, widget / wallpaper extensions killed on check-in timeouts (done 2026-12-04, xnu 1248-1251: overflow to Silver, MIXED-GRANULE 16; shadow budget + energy model xnu 1254-1255, kernel run-47238882182, MIXED-GRANULE 17; open: live widgets cost ~30 fps animations in the first two minutes)
in the busy first minute after boot (Photos widget stays a placeholder: GPU-PLAN 2026-11-28 20:35), the
GPU stop during boot that nothing notices (bg1: "gpu 100 %, sub 0", no recovery).

# Priority plan (2026-11-27, after the metrics of xnu 1160-1163)

The order work is done in until the user changes it. Each item ends with a bench (tools/bench.py, LVM
metrics), screenshots where the picture could change, and a line in GPU-PLAN.md / LEFTOVERS.md.
Base: kernel run-46077885435 (to 1167) + userland 46079146807, Gold 1747 MHz, GPU 300 MHz.

## P1 - fps: memory traffic of a frame

Measured: fps follow neither the CPU clock (1401-2208 MHz) nor the GPU clock (300/600 MHz); the GPU is
busy 94-96 % on the home screen at either clock; lower DDR lowers fps. So a frame is limited by how much
memory it moves. No picture quality may be traded.

1. Count what our GL layer (eagl.c) and Mesa move per frame in the App Library and in Settings: preserve
   copies, zero uploads, IOSurface refills, sums, resolves - in KB a frame (a counter line per second).
2. Remove or shrink the biggest mover that the picture does not need (e.g. copy only the damaged part,
   no upload for a surface that is fully redrawn).
3. Fixed waits in the frame path (fence polling, presenter) once the traffic is down.

4. (done 2026-11-28, xnu 1167 + userland patch_scanout.py) 87 % of display frames were copied into the
   surface the panel still showed; the end-of-frame copy now goes to one of four scanout surfaces
   (0 % in view, fps unchanged). Next here: the 7-20 screens of pixels a frame and the 0.85 us memory wait.
5. (done 2026-11-28, patch_flushwho.py) the display copy is put off at CA's mid-frame glFlush
   (glskip, default c0x1884b62e0): home 14.6 -> 20.6 fps, 51 -> 32.5 Mpx a frame.
6. (done 2026-11-28, patch_canvas.py) both display surfaces drawn in one texture: no preserve copy;
   Settings 20.5 -> 17.1 Mpx, home 21.2 fps. GMEM measured again: slower (rejected).
7. (done 2026-11-28, xnu 1170-1171) the home screen waits on a fixed ~800 ns GPU memory latency (not
   DDR bandwidth: same fps at DDR 1017 and 1804 MHz); GPU DVFS 300 <-> 600 MHz by default: home
   21.4 -> 24.4 fps. Next: the rail with the clock (power), why the latency is ~800 ns (VBIF / bus
   settings against Linux), native resolution (1125x2436 is drawn, panel is 1080x2340).
8. (2026-11-28, profile pf7) backboardd on the home screen: surface_changed 15 % of its CPU
   (patch_sumfast.py: -21 % of that). The ~800 ns latency: BIMC port already bypass, SMMU identity -
   taken as the SoC's own. Next: modify bits from the kernel instead of sums (own wired surfaces),
   sharing app surfaces needs SMMU translation (gpu_identity=0).

## P2 - safety: temperature (done: xnu 1165)

No thermal control exists (stock: core limit 70 C, hotplug 105 C, reset 115 C). A step-down of the Gold
clock above a limit (lv_gold_set_l, TSENS in LavenderMetrics) with a boot-arg for the limits.

2026-12-06, **thermalmonitord sees the sensors** (xnu 1284, mk_thermalhid.py, kernel run-47701630941): 33 HID
temperature services (usage 0xff00/5) named after D22AP-Info.plist's matchNames - "PMGR SOC Die Temp Sensor0-3" and
"ACC Temp Sensor0-2" (plain/Avg:/Max:) from TSENS (Gold 3-6, rest, GPU 8, Silver 1-2), "PMU tdev1-5/tcal/tjunc",
TG0B, TG0V, NAND CH0 temp, mic1, mic2 from the battery thermistor (mic1/mic2 are callback sensors: an event every
lv_temp_push_ms, 2000). Runs th1-th3 (sweetstderr=thermalmonitord + OS_ACTIVITY_DT_MODE): th1 lacked TG0B, th2
mic1 + NAND ("partial sensors" every 20 s); th3 complete, no "Could not discover" line, thermalmonitord ~0.5 %
CPU with its log on stderr. What it cannot do yet: act - CLPC, PPM, PMGR, AppleVTempDispatcher are missing
("Could not send temperature" each cycle), so iOS gets thermal pressure levels but the clocks stay with the
kernel guard (1165). lv_temp_hid=0: off.

2026-12-06, **battery gauge above 4.0 V** (xnu 1285, mk_battfail.py, kernel run-47704729761): the PM660 battery
voltage register was read as signed 16 bit (122.07 uV/step), so from 4.0 V up (lavender charges to 4.4 V; a phone on
the cable stays there) it came out near -3.6 V and every poll fell back to the fake 100 % / 4200 mV / 25 C (run bf1,
found by the new failure log). Unsigned now: run bf2 measured from the first poll (100 %, 4362 mV, 37 C). Failed
polls are logged with the reason, and after a good sample the last values stay for lv_batt_hold polls (30 = 5 min).

2026-12-07, **black screen with the spinner at unlock = full disk** (xnu 1289, mk_hfsgrow.py, kernel run-47717999899):
SpringBoard and duetexpertd exited on SQLITE_FULL (ProactiveSupport) because the 16 GiB HFS image filled up
(VeryLowDisk every boot) while the userdata partition is 52 GiB. Once the root volume is read-write the kernel grows
it to the partition with hfs_extendfs (run hg1: 52087 MiB, ~35 GiB free; hg2 clean). lv_hfs_grow=0: off.

2026-12-07, **sensors come up on the ADSP** (xnu 1290-1291, mk_snsreg.py + mk_snsprobe.py, kernel run-47732334596):
SDM660 sensors (SSC v1) run in the ADSP and need the apps-side registry service SNS_REG2 (QMI 0x10f), which Android's
sensors.qti hosts - not FastRPC. The kernel now announces 0x10f and serves sns.reg, built locally by
tools/mksnsreg.py from the vendor sensors.qti layout (100 groups, 2440 items) and sensor_def_qcomdev.conf (304 values;
never from persist), shipped in the payload's firmware archive. With it the SSC reads 78 groups, writes 4 (kept in RAM)
and brings up SMGR 0x100 and the SAM services. SMGR lists ACCEL+GYRO (ICM20607), MAG (AK09918), PROX_LIGHT
(stk3x3x); a 5 Hz REPORT streams real data (run sp3: accel 0.07/9.00/-4.21 m/s2, gyro bias 0.02 rad/s, light 42 lux).
Next: hand the samples to iOS (rotation, auto-brightness, proximity, compass).

2026-12-07, **sensors reach iOS** (xnu 1292, mk_snshid.py, kernel run-47784153409, run pwi5): six HID services
(accelerometer, gyroscope, compass, ambient light, proximity, orientation) fed by SMGR BUFFERING reports (msg 0x21,
one per sensor, like Android's sensors.ssc.so). Accel 10-50 Hz and gyro up to 100 Hz follow the iOS clients'
ReportInterval; light and prox run at a fixed lv_sns_lphz (5 Hz) from SMGR's start, because SMGR takes them only in
the client's first burst right behind an accel add (later adds are refused or silent, LEFTOVERS). Light reads 24-42 lux
indoors with ALS_FACTOR (registry item 106) set to 100 by tools/mksnsreg.py (0 gave 0 lux); backboardd logs
"ALS first event" and "Proximity first event". PROX_LIGHT was missing from the ADSP's list in most boots of a warm phone (battery at 41 C and more: 0 of 63
boots had it; at 38 C and less 7 of 8): the hub finds its sensors anew at every start, switching each one's supply on,
waiting the configured time (5.7 ms for this chip) and reading its id once. Android's device tree keeps that supply,
PM660L L3, always on; here the hub was its only voter, so the chip had 5.7 ms from power-on. xnu 1608 (mk_snsrail.py,
`lv_sns_rail=0` off) votes L3 on at the hub's own 3.0 V before the ADSP starts: 3 of 3 boots at 41-43 C have the sensor
at the first query (runs q22e97-99). The repeated query of 1292 stays as a net.
SpringBoard's IONameMatch "als" finds nothing, as on the iPhone X (no such node in D22AP; ALS comes from the AOP).
Auto-brightness end to end with the sensor alive (2026-12-24, stand-in light levels through `lv:snsfake 1 LUX`, in Camera so
that the display does not dim for idleness; backlight level of 2047): 0 and 100 lux 0x29, 1000 lux 0x5b, 10000 lux 0x161 within
3 s, back to 0x5b at 1000 lux; in the dark iOS comes down slowly. (The stand-in is a Q16 number: 32767 lux at most.) Open: the call
proximity needs the user's check (MANUAL-CHECKS item 10). The held rail's cost with the display off (run q24p1, one boot, on the
battery, 2.5 minutes each): 741 and 747 mW with the vote, 727 mW with it dropped (`lv:rpm ldob 3 swen 0`) - 15-20 mW, at the edge
of what one run resolves; the rail also feeds the fingerprint reader.

## P3 - GPU stability

- A hang the soft reset does not recover: power-cycle the GPU and start the CP again.
- `gpu_mhz` (reports MAX_FREQ only, boots with 600 hung) and `lv_gpu_mhz` (the real clock): one argument,
  and find what user space does with MAX_FREQ.

## P4 - Gold at 2208 MHz inside the stock voltage

PM660 S2 + S3 to 872 mV, array power mux to APC (0x179d0010 = 2, status 0x179d0018 & 0x1f == 3), then
948 mV, then L 115. Only after P2. Gain: single-thread speed (app start), not fps.

## P5 - functions

Battery level (done: xnu 1168, PM660 fuel gauge; temperature fix in 1168 after bench ab1), AegirPoster crash loop (lock-screen
flicker; done 2026-12-02 with LVMetal stage 1b - no crash since, checked again 2026-12-03 in runs bu7 / bu8; its Planetarium
poster stays behind locationd -> fairplayd, METAL-PLAN), webbookmarksd crash loop (done 2026-12-03, xnu 1247: Sandbox container path fails for a process with no container, kernel run-47186712522), Bluetooth A2DP (done 2026-12-03, BT-PLAN),
stale keyboard band; driverkitd killed once at every boot (done 2026-12-03, xnu 1246: jetsam, 7 MB against Apple's 6 MB daemon limit - NSData
"mapped if safe" read files into memory because F_GETPROTECTIONCLASS failed on our HFS root; now class D, run dk3: no kill,
idle 2-4 % CPU, kernel run-47179987065); purple switcher cards (done 2026-11-28: ASTC hidden from CA,
patch_noastc.py).

GPU memory through the SMMU (user, 2026-11-29: "SMMU is the ideal variant"): stock reservations and the
modem pool (xnu 1189: 0x96000000) at the start, iOS and the GPU share the rest (~3.45 GB) by load. The GPU
maps scattered pages through its SMMU (gpu_identity=0, as KGSL and Apple's DART do) instead of the fixed
identity-mapped pool. DONE 2026-11-29 (xnu 1191-1197, run dm1): SMMU by default, 3392 MB for iOS,
pool 128 MB for the window server's screens.
The contiguous "midmem" variant is skipped (wired kernel pages fragment the low RAM).

Power off and restart from iOS (done 2026-12-24, xnu 1609 `mk_haltrestart.py`): reboot(2) - "slide to power off", Settings >
General > Shut Down - ends in the platform's PE_halt_restart, which no driver had taken: the kernel span for ever under the
spinner. The USB driver, which resets the phone for `lv:fastboot`, takes it now: the file systems and the card's cache out, then
the PM660's PS_HOLD reset - type WARM with the restart reason "bootloader" for a restart (iOS starts from the boot loader on this
phone), type SHUTDOWN for a power off. `lv_halt=0`: as before; `lv_halt=2`: a power off ends in the boot loader too. Checked with
`lv_halt=2` (run q24d3, Settings > General > Shut Down, the slider): launchd's shutdown takes 11 s, "CPU halted", the handler's
lines, the phone in fastboot. The SHUTDOWN type itself needs the user: the phone dark, and where the next power-on lands (the
restart reason does not survive a cold reset, so probably not a power-down either: Volume Down + Power for the boot loader).

Calls and SMS (user, 2026-11-29): the modem registers; CommCenter allows SOS only because the device is
not activated. Next big item after graphics: a local activation state (as factory units), test with a
SIM. No Apple server is faked. Seen 2026-11-29 (user): the home screen's status bar often shows no
network item while Settings' always does (also in identity runs, e.g. pm1) - check SpringBoard's own
status bar data (SOS-only / no SIM state) with the calls work.

Installing apps (user, 2026-11-29: "ordinary apps must be installable"; FaceTime / iMessage not needed):
App Store needs activation + FairPlay (device keys) - not reachable. Route: unencrypted IPAs (open-source
and developers' own builds) through installd with our code-signing stand-in; installer from the PC over
USB first, then on the phone (Safari download -> open .ipa). Apps that draw with Metal or need App Attest
will not run until there is Metal. No decrypted App Store IPAs from third-party sites.

# Final stage (user, 2026-11-29)

At the end the repository holds only the finished solution and everything about it. Still to do then:
regenerate the whole xnu patch chain from xnu/src so that no patch carries notes about earlier work
(xnu/patches 1003, 1016, 1020, 1021, 1028, 1029, 1030, 1120 and mk_thermal1.py's emitted TSENS comment
still do), rewrite the docs as the description of the finished port, and - only with the user's yes, it
rewrites published history (force push) - drop the earlier history from GitHub.

# PosterBoard emptied Application Support at every boot (2026-12-17, xnu 1487)

Found from ScreenTimeAgent's abort (half of the boots it was started in): its store was deleted while open. lv_rmlog
(xnu 1486, prints who deletes paths with a given text) named PosterBoard. On an iPhone its home is a data container and
it clears ~/Library/Application Support of what it does not know; without the Sandbox its home is /var/mobile, so it
deleted everybody's folders there, about 100 files a boot: FileProvider, UsageTrackingAgent, ProtectedCloudStorage,
adprivacyd, promotedcontentd, remotemanagementd. mk_posterkeep.py refuses it what the sandbox would (EPERM outside its
own PRB/PBF names). Runs pk12171-3: nothing foreign deleted, no ScreenTimeAgent abort, wallpaper and lock screen as
before. Other programs that should live in a container share /var/mobile too; no other one was seen deleting.
