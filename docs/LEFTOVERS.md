# LEFTOVERS: tries, diagnostics and workarounds still in the kernel and the iOS image

Audit 2026-11-26, read only. Kernel: patches 1000-1112 (113, all applied in
`ci/run-45476170670/tree/xnu`, one commit each). Image: `tools/wsl/mkroot.sh` (runs the base's
`sweet-root-tweaks.py`, log `images/mkroot.log`) plus the local `downloads/root-files/launchd.plist`
written by patch 1035. Evidence = generator docstrings (`xnu/src/mk_*.py`), the tree, MODEM-PLAN.md,
BT-PLAN.md, GPU-PLAN.md, PLAN-DRIVERS.md, AUDIO-PLAN.md.

Classes: **FIX** needed. **DIAG** logging/diagnostics only (gate given: *default-on* or the boot-arg).
**TRY-FAILED** did not help per later docstrings/docs, still in the tree (*active* or *inactive* =
off unless a boot-arg). **SUPERSEDED** replaced by a later patch (code still there unless noted).
**WORKAROUND** stubs/disables/masks an iOS or hardware function instead of fixing the cause.
"emul." = deliberate emulation of iPhone hardware (by design, not a workaround).

## Display / GPU (29)

| Patch | Class | Evidence / note |
|---|---|---|
| 1000 console-display | FIX | splash console |
| 1004 fit | FIX + DIAG | fit is used; touch report log *default-on* (`sweettouchdiag` default 40) |
| 1009 gpu-power | FIX + DIAG | `lavender_gpu_probe(7)` used by 1014; stages 1-6 only via `lv_gpu=N` |
| 1011 gpu-zap | FIX | used by `lavender_gpu_bringup()` |
| 1012 gpu-smmu | FIX + DIAG | mode 10 used; `lv_gpu=9` read-only dump, `lv_smmu_impl` path "hung the phone" |
| 1013 gpu-cp | FIX + SUPERSEDED | `a5_hw_init` used; `lavender_gpu_cp()` ring/fence test only with `lv_gpu=11` (1014 has its own cp_start) |
| 1014 redwood-gpu | FIX | gpu=1 path |
| 1015 userland-install | FIX | GPU userland, bbd_wrap |
| 1016 pool-subranges | FIX | lock-screen hang fix |
| 1017 sample-kernel-stacks | DIAG | SMK/SMM lines, sampler *default-on* (`sweetsample` default "SpringBoard,backboardd") |
| 1018 surface-stats | DIAG | SMS line, same sampler |
| 1019 zombie-no-pixels | FIX | "wired 1700 -> 219 MB" |
| 1020 mdp-direct | FIX | |
| 1021 qseed3-fit | FIX | provisional ("Scaling is NOT final", GPU-PLAN) |
| 1022 shot-scanned | FIX | test tooling (lv:shot) |
| 1023 copy-then-switch | FIX | |
| 1024 push-stats | DIAG | extra line on the RedwoodGPU 5 s stat |
| 1025 splash-clear | FIX | |
| 1026 gpu-600mhz | TRY-FAILED, inactive | "Home stayed at ~8 fps whether ... 300 or 600 MHz"; keep for planned DVFS |
| 1027 fps-paths | DIAG | `sweetfps=1` (in e7 boot-args, so on in tests) |
| 1028 vsync-hz | TRY-FAILED, inactive | `sweetfb_vhz`; memory note: "600 MHz, vhz, lock, arena gave nothing" |
| 1029 surface-arena | TRY-FAILED, inactive | "none by default: measured, hardly used"; 296-line patch |
| 1030 intf1-vsync | FIX since 1173 (2026-11-28) | the tick from the panel is the default now (`sweetfb_lock=0` off); it failed before because vsyncNext never waited under 12 ms (a 127 Hz panel's rule) and threw ticks away on the 60 Hz panel |
| 1031 fps-gaps | DIAG | `sweetfps` |
| 1032 sampler-timing | DIAG | |
| 1033 cpu-by-process | DIAG | SMC line, sampler default-on |
| 1034 lock-offset | TUNABLE | `sweetfb_lock_us` (300): where in the panel's frame the tick falls; in use since 1173 |
| 1303 fb-planealign | FIX | DisplayPipePlaneBaseAlignment as {PlaneBaseAlignmentLinear}: VideoToolbox threw `-[__NSCFNumber objectForKey:]` and killed mediaserverd on every video (`lv_fb_planealign`, default 64) |
| 1305 surface-plane-stride | FIX | IOSurface plane record: bytes per row at +0x10 (was +0x08, read by nobody): multi-plane surfaces had stride 0, H264SW wrote 4 GB past the frame |

## Touch (3), power (2), storage (1)

| Patch | Class | Evidence / note |
|---|---|---|
| 1003 touch | FIX | polled, not IRQ (PLAN-DRIVERS item 4) |
| 1007 input | FIX | test tooling (lv:tap/swipe) |
| 1010 touch-edge | FIX | |
| 1008 perf | DIAG | 128 MB memcpy measured on *every boot* (+2 s); DDR vote only with `lv_ddr_khz` |
| 1042 wled-backlight | FIX | |
| 1002 emmc | FIX | |

## Modem core (9)

| Patch | Class | Evidence / note |
|---|---|---|
| 1043 modem-fat | FIX | |
| 1044 modem-mba | FIX | |
| 1045 modem-bus-clock | FIX + DIAG | register dump only on a failed start |
| 1046 modem-qdss | FIX | Linux proxy clock; `modem_qdss=N` diag knob |
| 1047 serror-record | WORKAROUND | `lv_serror=1` required with modem=1; SError cause "still unexplained" (MODEM-PLAN) |
| 1048 smem-cached | FIX + DIAG | item lists logged at GLINK start and in every summary |
| 1049 rmtfs-buffer | FIX | |
| 1050 modem-diag | FIX + DIAG | GLINK open acks, 8-deep FAT = fix; unserved-QRTR log, TZ log tail = diag |
| 1075 diag-servers | FIX | the real cause of "Task starvation: diag" |
| 1212 q6-started-no-reads | FIX | no Q6SS reads after the Q6 runs: bus error = SError on Gold ("SError x2" every boot), kernel data abort on Silver (mixed phase C) |

## Telephony / ABP (19)

| Patch | Class | Evidence / note |
|---|---|---|
| 1036 ipappender | WORKAROUND | stub: "accepts every call, answers zeroes"; tracked as temporary (PLAN-DRIVERS) |
| 1038 baseband-service | WORKAROUND | stub AppleBaseband; tracked as temporary |
| 1057 abp-observe | FIX | base of the stand-in (`abp=1`); logs every call |
| 1059 bb-verbose | DIAG | `abp=1` (on in the working set): first 300 calls per service |
| 1062 bbfw-folder | FIX | unpacks Mav17.Release.bbfw to preboot |
| 1063-1070 | FIX (emul.) | boot stand-in pbl/Sahara/mission, pipes; 1065's DIAG-ping answer unused ("booted WITHOUT a DIAG ping") |
| 1064 qmux-bridge | FIX | |
| 1071 qmux-log | DIAG | **default-on** with abp=1: `qmux_log` default 1500; QMI payloads (IMEI/IMSI) in the USB log |
| 1072 modem-mode | FIX (emul.) | `modem_mode=0` does what an Apple baseband does |
| 1073 abp-reset-survive | FIX | |
| 1074 qmux-log-80 | DIAG | 80 bytes per message, same privacy note |
| 1076 uim-provisioning | FIX (emul.) | |
| 1079 abp-abort-reads | FIX | "built but not yet seen in a reset" |

## Wi-Fi (18)

| Patch | Class | Evidence / note |
|---|---|---|
| 1051 modem-wlfw-off | DIAG | `modem_wlfw=0` bisect switch (still in cc-run.ps1) |
| 1052 wlan-power | FIX | Android votes the same rails; was not the hang cause |
| 1053 wlfw-steps | DIAG | `modem_wlfw=N`, `modem_wlhost=0` bisect |
| 1054 wlan-rails-readback | DIAG | **default-on**: PMIC read before/after every WLFW power-on |
| 1055 wlan-smmu | FIX + DIAG | identity used by wifi=1 (1080); `modem_smmu=1` dump; `modem_smmu_cb` knob |
| 1056 wlan-msa-zero | TRY-FAILED, active | "region zeroed ... - no change"; zeroes 1 MB every boot (`modem_msa0` default 1); pin_connect flag same |
| 1077 wlfw-bdf-after-cap | FIX | the real cap-hang fix |
| 1078 wlfw-bdf-crc | FIX | as ath10k |
| 1080 wlan-addresses | FIX | |
| 1081 wlan-mac-persist | SUPERSEDED, active | "persist has no MAC file"; ext4 reader still runs first (`modem_mac` default 1) |
| 1082 wlan-mac-names | SUPERSEDED + DIAG | lists persist file names every wifi boot |
| 1083 wlan-mac-nv | FIX | NV 4678 (works with 1084) |
| 1084 diag-handshake | FIX | |
| 1297 wlan-stat | FIX + DIAG | watch loop stays at 1 ms while Wi-Fi is busy (`lv_wlan_busy`), 256 HTT TX slots (`lv_wlan_txslots`), NOISE/RATE answers; `lv_wlan_stat=1` LVW/LVN lines |
| 1299 stderr-long | DIAG | long stderr writes printed whole (`sweetstderr`) |
| 1300 wlan-ht | FIX | HT20 + WMM join (`lv_wlan_ht`, default 1): fast.com 7.5 -> 30 Mbit/s (wf5) |
| 1301 wlan-country | FIX | COUNTRY_CODE get/set + PHY_MODE get: wifid stops retrying the locale every second |
| 1302 wlan-lqm | FIX | RSSI_CHANGED (39) link-quality events while joined (`lv_wlan_lqm`, `lv_wlan_lqm_ms`) + LQM_CONFIG: status-bar Wi-Fi bars |

## Bluetooth (39)

| Patch | Class | Evidence / note |
|---|---|---|
| 1085 bt-b1 | FIX | `bt=1` |
| 1086 bt-bob-loopback | FIX + DIAG | BOB rail = fix; UART loopback self-test runs every bt start |
| 1087 bt-flow-control | FIX | |
| 1088 bt-firmware | FIX | |
| 1089 bt-diag-no-ibs | DIAG (+FIX) | tag 17 bit 7 clear = fix; 1 s raw "after firmware" dump still runs every start |
| 1090 bt-silent-after-fw | TRY-FAILED, dead path | "Every try (again, IBS wake, no CTS) got nothing"; cause was NVM baud (1092) |
| 1091 bt-nvm-layout | SUPERSEDED, removed | "The per-tag and dump logging of 1091 is dropped" (1092) |
| 1092 bt-nvm-container | FIX | |
| 1093 / 1094 | FIX | address order + DT, uart1 nubs |
| 1095 bt-uart-control | FIX (emul.) | Broadcom VSCs answered in kernel |
| 1096 bt-olyhal | FIX (emul.) | fake vendor-id "Murata" so BlueTool picks the D22 script |
| 1097 bt-packets-trace | FIX + DIAG | packet cutter = fix; byte trace (200 packets each way) |
| 1098 / 1099 | FIX (emul.) | debug-ACL filter, Broadcom version reported |
| 1100 bt-trace-sessions | DIAG | trace restarts at every connect (bluetoothd restarts often: log flood) |
| 1101 bt-erroneous-data | FIX (emul.) | |
| 1102 bt-vendor-return | SUPERSEDED, removed | lines replaced by 1103 |
| 1103 bt-vendor-echo | FIX (emul.) | |
| 1104 chosen-macs | FIX | |
| 1106 bt-rx-stuck | TRY-FAILED, active | forced stale at 5 ms: "FORCE_STALE changed nothing" (1112); stuck-drop + overrun log = diag |
| 1107 bt-stale-imr | TRY-FAILED, active | 1108 run: "still 'packet stuck: have 485 need 486'" |
| 1108 bt-partial-word | TRY-FAILED, active | 1109 run: "the tails are still lost"; matches Linux, may stay with the real fix |
| 1109 bt-fast-poll | TRY-FAILED, active | "whatever the polling speed, so not a race"; 20 us busy-poll 20 ms after traffic (CPU) |
| 1110 bt-stale-log | DIAG | first 60 stale events, every bt start |
| 1111 bt-stuck-regs | DIAG | regs + extra FORCE_STALE at a stuck packet |
| 1112 bt-rxstale-last | TRY-FAILED, active | IPR 31 \| 0x20; did not help either (user) |
| 1232 sklog | DIAG | `lv_sklog=1`: Skywalk SK_ERR / SK_D lines to the USB log |
| 1234 bt-rx-race | TRY-FAILED, active | RXFS read before the stale bit: strays and restarts stayed; harmless order, kept |
| 1235 bt-rx-trace | DIAG | `bt_debug=2`: every receive poll (SNAP, taken, FIFO words) |
| 1236 / 1237 bt-rx-sync | TRY-FAILED, replaced | count clamped to / freed from the FIFO's words: lost bytes / read past the FIFO; replaced by 1238 + 1241-1243 |
| 1239 / 1240 bt-rx-arm | TRY-FAILED, removed (1244) | `bt_rearm`: no DMRX write after a batch - the stale event for the last bytes never came |

## Other (13)

| Patch | Class | Evidence / note |
|---|---|---|
| 1001 usb-log | FIX | debug channel (infrastructure) |
| 1005 keys / 1006 rtc | FIX | RTC write refused by the arbiter (logged) |
| 1035 root-files | FIX | writes the local launchd.plist (see image table) |
| 1037 crash-scan | DIAG | always on for signal 6/5 crash reports (cheap) |
| 1039 no-container-empty | FIX | |
| 1040 scan-killed | DIAG | `sweetscan=NAME` |
| 1041 sandbox-extensions | FIX | consistent with the allow-all Sandbox stub |
| 1058 / 1060 stderr-tap | DIAG | `sweetstderr=NAME` |
| 1061 amfi-dev-vars | DIAG | only for the `sweetstderr` process |
| 1105 mgreset | DIAG | one-shot tool, `lv_mgreset=1` |
| 1245 crash-mem | DIAG | CRASH line "memory: footprint N KB, limit M MB" for a jetsam-killed process (always on, cheap) |
| 1246 protection-class | FIX | F_GETPROTECTIONCLASS = class D where the file system has no content protection: Foundation maps "mapped if safe" files again (driverkitd jetsam at boot) |
| 1247 no-container-fails | FIX | Sandbox "container path" = ENOENT for a process without CFFIXED_USER_HOME: SafariCore then asks LaunchServices for Safari's data container (webbookmarksd crash loop ~9 min after boot) |
| 1248 mix-auto-overflow | FIX | every process gets a 4 KiB shadow; DF / UT / BG threads overflow to Silver while the Gold load average >= lv_mix_load (widgets killed at boot) |
| 1249 mix-starved-to-silver | REMOVED by 1251 | "waited lv_mix_starve ms" take by an idle Silver core: nothing on top of the load overflow |
| 1250 mix-ui-stays-on-gold | FIX | backboardd, SpringBoard (lv_mix_noauto) and the foreground application (lv_mix_fg) never overflow |
| 1251 mix-overflow-default | FIX | lv_mix_load 256 by default; removes 1249's path |
| 1252 burn | DIAG | lv:burn FIRST COUNT MS (bound kernel threads) and lv:silver L: energy-model measurements (tools/emodel.py) |
| 1253 burn-modes | DIAG | lv:burn MODE 0 chain / 1 four streams / 2 512 KiB pointer walk |
| 1254 mix-trim | FIX | user shadow slices under a budget (lv_mix_uslices 4096, lv_mix_ureserve 64): trim all and refill on demand (pool ran out with every process on Silver) |
| 1256 gpu-who | DIAG | "RedwoodGPU who" line: GPU submissions and command words by process every 5 s (only backboardd submits) |
| 1255 energy | FIX | energy model: small utility / background threads prefer Silver when they fit, Silver has room and it is cheaper (lv_em=1; bench current -8 %) |
| 1359 metal-default + LVMetal `lv_metal_compute` | FIX (`lv_metal_plugin=0`: no Metal driver; `lv_metal_compute=0`: no kernels) | The Metal driver is named whenever the payload brings LVMetal.bundle, and LVMetal runs compute kernels by default. Before, both needed boot-args (lv_metal_plugin=LVMetal lv_metal_compute=100000) that no boot since 2026-12-03 had: SpringBoard without a device read the ATX wallpaper snapshots as the ASTC error colour (the switcher's cards behind pink, app snapshots flat), and with the device but no kernels the card of an app just left was black (VideoToolbox's scaling kernel never ran). Runs mt1210a-d, md1210a-c; fps as without Metal. At the final regeneration fold into mk_metalkeys.py. |
| 1360 wlan-width-log | KEEP (log) | The join log names the access point's width ("join: the AP: ht cap ..., operation: primary N, secondary N, any width N, vht N") and SERVICE_READY's ht_cap / vht_cap. |
| 1361 wlan-ht40 | FIX (`lv_wlan_bw=20`: never 40 MHz) | A 40 MHz channel when the access point runs one (HT Capabilities bit 1 + HT Operation secondary channel and any width): VDEV_START centre and mode HT40, our HT Capabilities, PEER_ASSOC 40MHZ + CW40, Apple80211 channel flags and rate 150. The user's router (channels 2 + 6): speed test 23.4 -> 34.9 Mbit/s; radio bytes during the test, runs alternated on 2026-12-10: 20 MHz 25 / 27 / 21.7 Mbit/s, 40 MHz 38 / 33 / 35 / 38 / 34 / 27 / 38.5 (kernel run-48496989575: 21.7 against 38.5 in the same minutes); the link holds over 3 minutes of display-off sleep (run wl1210a). Not twice: the router settles at MCS 4 on 40 MHz against MCS 5 on 20. iPhones and Android keep 20 MHz on 2.4 GHz for Bluetooth's sake - the user's check with the Bluetooth speaker during a download is pending (MANUAL-CHECKS); 5 GHz joins never tested (the router has none). |
| 1362 wlan-rx-stat | DIAG (`lv_wlan_stat=1`: the LVR line) + log | RX_ADDBA / RX_DELBA, TX_ADDBA / TX_DELBA_COMPLETE and the first HTT message of each kind in the log; with lv_wlan_stat=1 a line a second: transmissions to us by MCS, width, short GI, STBC, aggregation, frames per transmission, our frames per completion message. Showed that aggregation works both ways (20 frames a transmission to us) and that the rate is the router's choice. |
| 1363 wlan-mpdu-spacing | FIX | PEER_ASSOC's minimum MPDU start spacing: mk_wlanht.py's table was one step short for 2 / 4 / 8 / 16 us; now ath10k_parse_mpdudensity()'s (the router: 4 us, was sent as 2). No speed change measured. |
| userland mesa freedreno-a5xx-noastc.patch + gpu patch_hwastc.py (`glhwastc=0`) | GPU / switch | ASTC is sampled by the GPU again (default); `glhwastc=0` (FD_A5XX_ASTC=0) = decoded by Mesa on the CPU, as from 2026-12-03 to 2026-12-10. The CPU decode cost ~210 ms for each full-screen wallpaper snapshot, two at every unlock: a 0.43 s stall in the unlock swipe (user, 2026-12-10). Its reasons did not hold (purple cards = ImageIO's ATX layout; cstest T19 sampled an unwritten block). Runs ua1210a-c: longest gap in the swipe 61-85 ms (was 410-465), screenshots the same. If nothing shows up with ASTC, drop the patch, the switch and osmesa-compressed-fallback.patch at the final regeneration. |
| 1358 bl-curve | FIX (`lv_bl_gamma`=22/26/30, default 30) | The brightness slider (backlight-marketing-table, with `sweetbl=1`) follows x^3 instead of x^2.2. User, 2026-12-10: above ~80 % of the slider no change is felt. Checked first: iOS asks the table's nits the whole way (runs lb1210d, cc1210c: 0.80 -> 311, 1.00 -> 500 nits, no step above 21 nits, also in Control Centre where the user saw a jump near 95 % once: not reproduced), the WLED has no fault flag at 0xfff and the battery power rises up to the top (run ls1210c, `lv:chg off` + `lv:snsfake 1 LUX` sweeps: ~1.6 W at level 0xfff over the minimum). So the panel does get brighter; with x^2.2 the top fifth of the slider changed the light only 1.6 times (the bottom fifth 4 times). x^3 (about what iPhones do): 0.50 -> 65 nits, 0.70 -> 169 (run bc1210a), top fifth 1.9 times. User's eye check pending. |
| 1357 logo-settle | FIX (`lv_logo_settle` ms, default 300; `lv_logo_blwait` ms, default 2500) | With `sweetbl=1` the lock screen appeared a little dark after the logo and got brighter a moment later (user, 2026-12-10). Two causes: iOS fades the first frames in (nine sample points: brightness 1106 -> 3020 in ~1 s on some boots), and after its second display-on (the side button under the logo, 1339/1354) iOS sets the backlight level up to ~1 s after the first whole frame ("5 5 ... 500"). The logo now stays until the frames have not become brighter for 300 ms (2 s at most) and until iOS has raised the level (2.5 s after the first whole frame at most); that level goes out as it is. If it does not come (SpringBoard busy: run ls1210b, never before iOS's display-off) the highest earlier level goes out as in 1356 and a later one is reached in 8 steps (240 ms). The end of the logo from here happens once: the first version let the frame path and the vsync timer both end it, lv_logo_work ran twice and released the logo buffer twice (kernel data abort, restart into fastboot: run cc1210a; LVSTALL dump named lv_logo_work); the release is one at a time now. Runs ls1210c, cc1210b, bc1210a, ul1210a-c: one end, level right from the first lock-screen frame. DisplayBrightnessNitsNVRAM was tried as the level's source: it is always 140 nits, not the user's level - not used. |
| 1356 logo-backlight | FIX | With `sweetbl=1` the backlight moved under the boot logo (user, 2026-12-10: "the brightness drops on the logo"): CoreBrightness sets 71 nits ~9 s after the logo appears and then dims towards its first display-off (71 -> 5 nits). A level from iOS is now kept but not sent while the boot logo is held; at the logo's end the highest one asked under the logo goes out (the latest is the dim before iOS's display-off), see 1357. The logo itself stays at the bootloader's level (WLED 0x7ff). Runs lb1210a-d. |
| 1355 cam-id | DIAG (`lv:camid`) | Cameras, step 1: powers the three modules for ~2 s (VIO = PM660 L11 through RPM and left on, AVDD TLMM 46/62, DVDD PM660L GPIO 3/4 put back, resets, mclk0/1/3 at 19.2 MHz from the crystal, CCI 37.5 MHz), scans both CCI buses (0x08-0x77) and prints the chip-ID registers of every address that answers; clocks, pins and the camss GDSC go back as they were. Run cam1210a (kernel run-48451926142): CCI v1.6; bus 0: 0x18 S5K5E8 (0x5e80, depth); bus 1: 0x10 S5KGM1 (0x08d1, main), 0x36 OV13855 (0x00d855, front), 0x0c the focus actuator, 0x50/0x51 the modules' EEPROMs. Remove with the camera driver (the probe's power-up order and CCI code move there). |
| 1354 logo-wake-bl | FIX | With `sweetbl=1` the boot looked broken: logo, the lock screen for 0.5-1 s, then a dark panel until a key, with the poster processes at full load behind it (runs sn1210d, sn1210e; the user: "the boot looked laggy"). 1339 took the start of iOS's lit period from the "display on again" after iOS's early off / on pair; with CoreBrightness's display iOS lights the panel once and never blanks it early, the start stayed unknown and the logo went with the first wallpaper frame, just before iOS's display-off. Every display-on request during the boot counts as a start now, and an off under the logo after lock-screen frames have begun gets the side button too. Runs lw1210a / lw1210b (kernel run-48445725879): the logo stays until iOS's off (+13.0-13.5 s), the button, the lock screen live from +14.3-14.8 s for the rest of iOS's period; seconds at full load in the first 100 s: 20 (47-51 before, 18 without sweetbl). Left: with sweetbl=1 iOS's lit period after a wake is ~5.5 s (7.5 s without), so the first lock screen is seen for ~3.7 s; PosterBoard and CollectionsPoster still use more CPU than without sweetbl (22 + 18 s against 6 + 3 s) |
| 1353 usb-mux | DRIVER (off: `lv_usb_mux=1`) + FIX | Apple's USB multiplexer as a second interface (class 0xff/0xfe/2, bulk 0x02/0x82, WinUSB by itself, product id 0x0006): the host opens connections to TCP ports of the phone through kernel sockets to 127.0.0.1 (bsd/dev/sweet_mux.c; protocol version 2 as usbmuxd speaks it; 16 connections; port 7 = echo inside the multiplexer). PC side: tools/lvmux.py (`--probe`, `--forward LOCAL:PORT`, `--echo BYTES`). Run mx1210e (kernel run-48443547054): 2 MB and 8 MB through the echo port come back identical, 1.8 MiB/s each way. **lockdownd does not answer** (run mx1210b, lv:wait): launchd starts it at the first connection to 62078, and its main thread stays in start-up (the function with "bringup_stuff_ok") inside an obfuscated FairPlay MIG call to fairplayd.H2 - the same block as locationd and the Privacy page (no FairPlayIOKit). Until that has a route the user agrees to, nothing of lockdownd's (pairing, file transfer, install) works, so the interface stays off by default. FIX in the same patch, always on: every TRB of the USB driver has a cache line of its own. Two shared one: writing the IN TRB and cleaning the line put the old OUT TRB back over the length the controller had just stored, and that packet was taken as empty (run mx1210d: 4313 of 2 000 000 bytes missing; the log interface's commands had the same one-in-hundreds loss) |
| 1352 orient-time | FIX | The interface never rotated, and the motion sensors had the wrong axes. (1) locationd (CLOrientationNotifier::onIohidEvent) reads the sensor time of an orientation event from its first child - a vendor-defined event, usage page 0xff15, usage 2, eight bytes - and drops an event whose time is not later than the last ("Skipping stale orientation"); ours had no child, time 0, all dropped. The child is there now. (2) SMGR reports in its own frame (x up the screen, y to its right, z into it); the Android HAL swaps x and y and negates z, 1292 took the numbers as Android's: a phone standing on its side read as upright (run sn1210e: gravity 0 / -0.95 / +0.34 g). Swapped here for accelerometer, gyroscope and compass. (3) The rule gravity -> orientation: landscape left / right the right way round (x = -1 g is the left side down = 103), flat only when z carries 0.90 g (was: any axis needed 0.7 g, so a phone leaning back never turned), x against y 3:2 with the last answer kept in between, and a new orientation must hold for `lv_orient_n` (4) samples and `lv_orient_ms` (250). Run sn1210d: Safari turns with `lv:snsfake 2 103` and back; run sn1210f (phone turned by hand): 101 / 102 / 103 / 104 / 105 each with ~1 g on its axis. Kernel run-48434393871 |
| 1351 sns-fake | DIAG | `lv:snsfake KIND VALUE`: stand-in readings on their way from SMGR to the HID services (1 lux, 2 gravity for orientation 101-106, 3 proximity near / far, `0 0` off) - what iOS does with the sensors without a hand on the phone. Run sn1210a (`sweetbl=1`): 2 lux - the backlight slides down for as long as it lasts (0x33b -> 0x73 in 25 s), 20000 lux - up to 0xff9 in 3 s: auto-brightness works |
| 1350 blank-swap | FIX | Seen by the user: the boot console for a moment after the logo, at the start of every display-off, sometimes at the side button on the lock screen; at wake first the middle of the picture, then the rest. (1) backboardd ends a screen period with a swap that has no layer; the copy path left its back buffer as it was and flipped to it - the oldest picture there (the console of the boot, when it is on). Such a swap is now a black frame ("swap N has no layer to show"). (2) Under the boot logo every iOS frame was put on the panel and the logo put back right after; the MDP flush is now held to the end of present(), one flush with the logo in place. (3) iOS's first frame after display-on has only the middle band (its wake animation), the whole picture comes ~200 ms later with the second; the backlight's fade-in (1311) started with the first. It now starts with the second frame (`lv_wakeramp_frame` 2) or `lv_wakeramp_settle` (300) ms after the first, counted where present() puts a frame on the panel; display-on also asks for the top CPU and GPU clocks (`lv_gpu_wake_hi`). Run d1210c: "backlight fades in" on the whole frame at +630..765 ms in every wake, full brightness under 1 s. Kernel run-48426059138. To be seen by the user |
| 1349 thermal-act | DRIVER + DIAG | thermalmonitord had its sensors (1284) but nowhere to write what it decides ("Could not find CLPC service"). Read from its binary: package power to AppleCLPC (`` `pkg-avg-therm-power-target `` and two more, watts 8.24 fixed point, 65 W = no limit), GPU power to IOAcceleratorES (`AbsoluteTarget` mW, 65000 = no limit), the older CPU shares to ApplePMGR. The three now exist; the smallest package target is a second cap of the Gold governor (the highest step whose cost fits, `lv_therm_ref_mw` 3500), a GPU target under `lv_therm_gpu_mw` (3000) holds the GPU at 300 MHz. `lv_therm_ios` 1 follow / 2 log only / 0 none. DIAG `lv:tempfake N`: every temperature iOS reads is N C higher. Run th1210d (+10 C): limits from 13 s on, a step every 5 s (3535 -> 43 mW; Gold 2208 -> 1958 -> 1747 -> 1113 MHz, GPU held), all the way back in 75 s after the fake ends. Run th1210c: four Gold cores busy for 4 minutes (chip 72 C) - no limit from iOS, it watches the board and the battery; the chip stays with the kernel's guard (1165). +25 C: iOS puts the system to sleep, which this phone does not have (panic, restart into fastboot) - not above +12 in tests. Kernel run-48421524868 |
| 1348 rb-fastboot | FIX + DIAG | A reset the kernel did not ask for (boot mj1: a fault in the firmware) started the stock system; the phone starts iOS only from fastboot, so somebody had to bring it back by hand. The restart reason "bootloader" (PMIC PON_SOFT_RB_SPARE, what `lv:fastboot` writes right before its reset; the bootloader clears it when read) is now written at the kernel's start too (`lv_rb_fastboot=0`: not). `lv:reset` clears it first (the installed system is wanted). DIAG `lv:coldreset`: the firmware reset with the reason left alone - run cr1: ends in fastboot. Kernel run-48411500286 |
| 1347 gpu-rail | POWER | The GPU sits on CX (PM660L S3). The kernel voted CX up once for the governor's top clock (smpb 3 and rwcx 0 at 0x180) and kept GPU PLL0 running; with the display off the DRAM vote drops and only these votes held CX at 852-860 mV. Now the GPU governor's loop follows the display: off = clock held at 300 MHz, PLL0 stopped, both votes to `lv_gpu_off_lvl` (0x100: CX 784 mV, what it had before the kernel voted at all; raised a level if CX reads below `lv_gpu_cx_min` 780); on = votes up, 3 ms, PLL0 locked again, within one governor period. Idle (joined, panel asleep): 610 / 599 mW (runs sj1, sj3) against 645-691 (`lv_gpu_off=0`: sj2 691, sg3 645, sf2 663, se1 665); display off/on cycles and the picture after them fine (gr1, gr2). `lv_gpu_off` bits: 1 votes, 2 PLL (default 3). Kernel run-48399273068. Measured and left: the DSI PLL off while the panel sleeps (one boot, 150 s before / after a poke of PHY CMN PLL_CNTRL 0xc994448): 581 -> 570 mW only |
| 1346 io-map-size | FIX | `ml_io_map()` takes addresses from an 8 MB submap and a mapping is permanent; all our drivers map there and the boot nearly fills it. A few more 16 KiB mappings at run time (boot sd1: the Silver clock register at every step; `lv:peek` maps at every call too) ended in the panic `kmem_alloc(io_submap, 16384): failed with 3`. Now 64 MB (address space only) |
| 1345 silver-dvfs | POWER | Idle, screen off, no radios: the Silver cluster cost 88 mW at its fixed 1747 MHz / 872 mV (runs pb3 632 mW, pb6 at 1113 MHz 602, pb7 cluster off 544). The Gold governor's thread now steps Silver too by its busiest core: L 58 / 73 / boot L (1113 / 1401 / 1747 MHz), PM660 S1 768 / 808 / boot mV (stock open-loop values here 695 and 777), rail up before the clock and down after it, a write that is not read back = rail to the boot value and voltage steps off. `lv_silver_dvfs=0`, `lv_silver_volt=0`, `lv_silver_mv_lo`, `lv_silver_mv_mid`, `lv_silver_min_l`; LVS line. `silver_set()` maps its register once now. Full system idle (joined, panel asleep) 645 / 663 / 665 mW (runs sg3, sf2, se1) against 678 without the steps (se3) and 690 before; Silver 99 % of the idle time at 1113 MHz / 768 mV; home-screen paging as smooth as without (5.1 % late frames against 5.2, runs sh1, sh2). Kernel run-48373830519. Measured on the way: GPU domain off / rails low (`lv_gpu_dvfs=0 lv_gpu_mhz=300`) 617 mW, `modem=0` 662 |
| 1343 idle-defaults | FIX + DIAG | Two once-a-second diagnostics off by default: the mirror's verifier (LVMIX verify / at / user, a call onto every 4 KiB core) every 60 s instead of 10 (`lv_mix_verify`), the LVT line (TLB misses, a call onto every core each second) off (`lv_tlbstat=1`). DIAG: `lv_metrics_self=1` = LVX line, the metrics thread's own cost per line (idle, lowest clock: LVM part ~5 ms, LVP ~1.8 ms) |
| 1342 lpass-clk | FIX | Reset into the stock system at the first sound of a boot (runs iq0, mj1; logs end inside the LPASS SMMU set-up). The code set bit 0 of the LPASS GDSC vote (0x17D034), but bit 0 is SW_COLLAPSE (1 = no vote), so the SMMU's clock ran only while the ADSP was awake by itself: 5 ms after the vote it was still off in ~2 % of the boots up to 2026-12-06 and ~50 % since 2026-12-08 (1390 logs), and came 5-76 ms later (runs lc1-lc4). Now around every access to the SMMU bit 0 is cleared, the clock voted, and the code waits for the clock's off bit (31 of 0x17D014) to clear (`lv_lpass_wait`, 500 ms at most; never came = the SMMU is left alone, next sound tries again); the domain's vote is given back afterwards. Runs mk3, mk4: clock on at once (`smmu clk 0x1 gdsc 0x80000000`), sound plays. `lv_lpass_wait=0` = as before |
| 1341 idle-irq | FIX | The audio (ADSP) thread looked at its FIFO every 2 ms (the light / proximity reports, ~30 messages a second, never let its idle wait start) and the USB thread read the controller's event count every 1 ms: 0.9 + 0.7 % of a core in idle (run kt1, `sweetsample=kernel_task`). Now SPI 157 (ADSP GLINK, edge) and SPI 131 (DWC3, level: masked in the handler, on again after the events were taken) wake them; USB at most `lv_usb_irq_ms` (5: what the log can lose before a reset) between rounds, falls back to the 1 ms look after 50 events without an interrupt or 2000 interrupts without an event. Runs mk1-mk4, pr2, kt2: log, commands and screenshots as before; audio 0.5 %, USB 0.18 %; with 1343 idle 690 mW / 162 mA with `lv_panel_sleep=3` (696), kernel_task 2.1 % (2.8). `lv_audio_irq=0`, `lv_usb_irq=0` = as before. Left in idle: lv_metrics_thread 0.66 %, the audio thread's ~29 wake-ups a second |
| 1340 modem-irq | FIX | The modem / Wi-Fi watch loop polled the GLINK FIFO and the copy engines every 1 ms while anything had moved in the last 500 ms; joined, a few frames a second arrive, so in idle it ran ~1000 times a second. Now (30 s after the modem's start) it waits for SPI 452 (GLINK, edge) and the copy-engine lines of 1338 (level; masked in the handler, on again after the engines were served) or a kick from iOS's side (a frame to send, scan, join), 100 ms at most, and polls 1 ms only for 30 ms after work; its clock follows real time. A line that is up with nothing to take (a send's copy-complete that came after the poll had seen the index move: engine 3, run mk1 17058 interrupts in the second of a join) gets HOST_IS cleared and a 1 ms sleep; >500 such a second for 5 s or 20000 interrupts a second = back to polling. Runs mi1, pq1, pq2, mk2-mk4: joined, traffic passes, a made-up deauth rejoins in 6 s, 2-5 interrupts a second in idle; idle 978 mW (1044 before), with `lv_panel_sleep=3` 696 mW / 164 mA (712); kernel_task 2.8 % (4.0). `lv_modem_irq` (0 = poll as before), `lv_modem_irq_ms` (100), `lv_modem_irq_hold` (30). sleh.c: a table of kernel-handled SPIs (lv_spin_set); pe_fiq.c: lv_gic_spi_edge. Not measured: Wi-Fi throughput after it (fast.com was 30 Mbit/s) |
| 1339 logo-wake | FIX | The first lock screen after the boot logo was seen for 1.3-2.5 s and then 1326 held a still copy of it for 4 s (the user: the status icons freeze as if the screen were off). Cause: iOS lights the display ~6 s before the lock screen's wallpaper is ready and puts it out a fixed 7.0-8.0 s after lighting it; touches on the lock screen do not move that (runs lk2-lk5: taps, a swipe; only a 0.9 s long press changed it). Now the logo stays until iOS's display-off, that off is not done, the side button is pressed once (SweetHID), and the logo goes with the first wallpaper frame of the new period: runs lw1-lw3 (kernel run-48287878322): logo ~2 s longer (+17.8..18.5 s), lock screen live ~5 s, then the usual fade. `lv_bootlogo_wake` (ms the lock screen should get, default 4000; 0 = off), `lv_bootlogo_period` (7500). Also: a frame drawn while iOS had the display off no longer starts the `lv_bootlogo` limit (3 of 8 boots ended the logo at +7.5 s, before the wallpaper). 1326's still frame is off by default (`lv_bootlogo_lock=0`); **its code (mk_logolock.py) goes when the patches are regenerated** (a plain revert conflicts with 1327) |
| 1338 wlan-ce-idle | FIX | With Wi-Fi on the modem DSP never shut down (`mss A N` stuck, ~130 mW in idle; Android: asleep 91 % of the time). Bisected with 1337 and a removed diag patch (lv_wlan_htc): HTC READY taken and nothing sent - 383 shutdowns in 150 s; one HTC connect sent - none. Cause: the polling driver left the copy engines' host interrupts off (HOST_IE = 0) and the status uncleared (HOST_IS = 1); stock enables copy-complete on engines 0-3, 9-11 and clears HOST_IS at every service. Both are needed (runs ie1-ie4, ci1, ci3: either alone - stuck). 500 s settle + 300 s, screen off, joined, link kept: 1001 / 1044 mW (pm1, pn1; 1329 / 1490 shutdowns), before 1138 (pj1); with `lv_panel_sleep=3` 712 mW / 168 mA (pn2), before 839 (pj2). Kernel run-48287878322. `lv_wlan_ceidle` (bits, default 7). Removed tries (no effect): destination write index through the shadow registers, MISC_IS written, lv_wlan_nobdf (no board data from the host: FW_READY never comes), WMI IDLE_PS_CONFIG before any vdev. WLAN_MODE off (lv:wlfw 22 01040004000000) also brings the sleep back - not needed now. Never lv:peek this block: two hard hangs |
| 1337 wlan-raw | DIAG | `lv_wlan_stage` (2 = HTC READY not answered, 3 = no WMI INIT, 4 = no HTT, 5 = no vdev / scan; default 9) and raw commands from the host: `lv:raw+ HEX`, `lv:wmi ID [HEX]` (a WMI command with this payload), `lv:wlfw ID [HEX]` (a WLFW QMI request with these TLVs); WMI events are logged for 3 s after one. Found 1338's cause |
| 1336 wlan-teardown | FIX | Every end of a joined link (the access point's deauth, a peer kickout, a leave, a new join) restarted the WLAN firmware 4-13 ms later ("pd-mapper: msg 24", "WLFW back on port"): the link was ended with VDEV_DOWN, PEER_DELETE, VDEV_STOP, and VDEV_DOWN on a running vdev is what the firmware falls on (runs dt2, dt3, td1; with no command it lived until the next VDEV_START, td9). Order now as qcacld: VDEV_STOP, PEER_DELETE, VDEV_DOWN. Runs td3, tdx321, tdx39291, fin1 (kernel run-48248690147): no restart, VDEV_STOPPED 12 ms later, joined again 5.8 s after the deauth, 135 frames sent / 0 failed after it. Waits between the commands made no difference; the step-sequence knob used to find it (lv_wlan_td) and lv_wlan_deauth_ms are removed |
| 1335 wlan-recover | FIX | After a restart of the WLAN firmware Wi-Fi stayed dead until the next boot (every scan and join: 60): the QMI handshake ran again up to mission mode, but ce_start() returned at once and HTC / WMI / HTT / the station kept the state of the old firmware. Now the restart resets the radio (wlan_radio_reset) and after mission mode the whole chain starts again on the same host memory. Tested before 1336 with lv_wlan_deauth_test=40 (runs dt2, dt3, td1, td9): firmware ready 2 s after the restart, joined again 23-25 s after it. With 1336 no known cause of a restart is left; this is for the unknown ones |
| 1334 wlan-keepalive | FIX | Idle and joined, the access point ended the link (deauth, reason 3 or 6) 215-406 s after the join in 9 of 12 long runs: it drops a station it has not heard for ~100 s. With lv_wlan_stat=1: iOS sent a frame every <= 12 s where the link lived (wk0, wk1), was silent for 66, 89, then 105 s where it died (wk2). The firmware now sends a null frame every `lv_wlan_keepalive` s (default 30, 0 = off; WMI_STA_KEEPALIVE). Run wk3: 226 s and 200 s without a frame from iOS, link kept for 560 s; pj1-pj3: 800 s each, no deauth. Tries removed: a receiver-address check on the deauth (the frames were for this station). DIAG kept: `lv_wlan_deauth_test=N` makes up a deauth N s after the join (found 1336, tests 1335) |
| 1333 mix-vp-always | FIX | The boot after a stall / guard dump could hang (boot ug2: "LVMIX cpu4 (E): still waiting for the mirror, 390 s", no root file system): printing the 63 KB dump delayed cpu3, the mirror's first build ended before cpu4 asked for 4 KiB mode ("4K cpus 0x0 ... vp 0x0"), and the V=P start table was built only if a CPU had asked by then. Now always built with lv_mix=2. Run ug3 -> ug4 (kernel run-48210013269): dump printed, 8 cores, full boot; the bad order itself did not come again in that run |
| 1332 wmi-queue | FIX | WMI command queue 6 -> 32: the five station power-save commands at the end of a join (1268) met a full queue and one was dropped - "NOT sent" in all 198 logs since 1268, so the station power save was never switched on. Idle, screen off, Wi-Fi joined (2026-12-09, panel not asleep): in the first minutes after boot (200 s settle, runs pw0-pw1b) 1517 mW before, 1291 / 1288 mW with 1332, 1455 with `lv_wlan_ps=0`; the later "steady state" runs pl1 / pl0 / plp (1143 / 1157 / 842 mW) were taken after the link had already died and the firmware had restarted (see 1334-1336), so they say nothing about power save. With a link that lives (1334-1336, 500 s settle, 300 s): 1138 mW (run pj1), 1277 with `lv_wlan_ps=0` (pj3) - the station power save is worth ~140 mW, 839 with `lv_panel_sleep=3` (pj2); `wifi=0` 1012. Joined or not, Wi-Fi in mission mode costs ~130 mW because the modem DSP does not sleep (the open point of 1286-1288). Run ws1: page loads and 1080p video streams with it, also after 90 s of sleep. Kernel run-48201762402 |
| 1330 reboot-guard | DIAG | `lv:fastboot` hung the USB thread once (boot vf1, 2026-12-09: no restart, no answer, the user's keys). `lv_reboot_guard=N` (default 10 s): a restart command that does not restart writes its step + the log tail to pstore and restarts into fastboot lock-free; `lv_usb_guard=N` (default 0, test boots 30): the same for a USB thread that stopped going round. Next boot: "LVSTALL: it was a hung USB command or thread: ...". Cause of that hang not found yet. Guard tested 2026-12-09 (runs ug1, ug3: `lv_usb_guard=2` and a 4.9 s `lv:swipe`): restart into fastboot, next boot names the command |
| 1211 stall-watchdog | DIAG | `lv_stall=N` (default 0): CPU records + log tail to pstore RAM, restart into fastboot; silent panics too. Found the 1212 cause |
| 1214 mix-user (phase D) | TRY-FAILED, inactive | `lv_mix_e=1`: daemons on Silver through 4 KiB user shadows; correct (verify bad 0) but slow home -10 % (ab series); mechanism alone free (an1/an2). Default 0 |
| 1304 crash-regs | DIAG | x0-x28 in the CRASH report for SIGSEGV/SIGBUS (found the H264SW stride 0 of 1305); costs nothing until a crash |
| 1306 rootfiles-corewifi | DIAG | optional root file CoreWiFi.plist (feature flag CoreWiFi/DebugLogging: auto-join steps on stderr); does nothing unless the payload carries the file (local, Apple's, never in the repo). Found the auto-join threshold of 1309 |

## iOS image and boot-args (outside the patches)

| Item | Where | Class | Note |
|---|---|---|---|
| `_PanicOnCrash` -> `_PanicOnCrasX` (7 jobs) | sweet-root-tweaks `launchd()`, kept in local launchd.plist | WORKAROUND | hides crash-loops of containermanagerd, lockdown, trustd, watchdogd ... |
| CommCenter jobs removed | sweet-root-tweaks | SUPERSEDED | put back by local launchd.plist (1035) |
| VirtualAudio.plugin -> `HAL.disabled` | sweet-root-tweaks `audio()` | WORKAROUND | AUDIO-PLAN: undo once an audio device exists |
| `StartRecorderServer=false` (3 MediaToolbox plists) | sweet-root-tweaks | WORKAROUND | reason was "without a GPU"; GPU now works - retest |
| SpringBoard `BKNoWatchdogs`, `FBLaunchWatchdogExceptions` | sweet-root-tweaks prefs | WORKAROUND | watchdog kills off "one slow CPU path" |
| Setup/migration/mini-buddy skipped, no cloud-config UI | sweet-root-tweaks prefs | WORKAROUND (bring-up) | acceptable until activation is solved |
| `BT_HCI_TRANSPORT=H4BC:POSIX:...` on bluetoothd | local launchd.plist | WORKAROUND | avoids the Skywalk control `com.apple.uart.sk.bluetooth` |
| `OS_ACTIVITY_DT_MODE=YES` on CommCenter, CommCenter-noncellular, BlueTool, bluetoothd, wifid (2026-12-07, auto-join + status icon) (+`OS_ACTIVITY_ENABLE_DYNAMIC`) | local launchd.plist | DIAG, always on | log mirroring overhead |
| `wdt=-1 wdt_test=no_user_checkin`, `sweetbattery=0 sweetchg=0`, `sweetfb_stayon=1` | e7 boot-args (base) | WORKAROUND | watchdog off, battery/charger off, display-off ignored |

## Counts (113 kernel patches, primary class)

| Class | Count | Of which |
|---|---|---|
| FIX | 70 | ~14 deliberate emulation (ABP stand-in, BT Broadcom translation); 9 carry a DIAG part |
| DIAG | 24 | ~10 default-on: sampler (1017/1018/1033), 1008 memcpy, 1024, 1054, 1071/1074 (abp=1), 1059, 1110, plus 1004 touch log |
| TRY-FAILED | 12 | active: 1056, 1090 (dead path), 1106-1109, 1112; inactive: 1026, 1028, 1029, 1030, 1034 |
| SUPERSEDED | 4 | code left: 1081, 1082 (+ 1013's cp path); removed: 1091, 1102 |
| WORKAROUND | 3 | 1036, 1038 (tracked stubs), 1047 (SError masking) |
| Image/boot-args | 9 items | 7 WORKAROUND, 1 DIAG, 1 SUPERSEDED |

## New open items (2026-11-27 evening)

- Lock screen flickers after Power (user video 19-59-57: red poster <-> pale picture ~4 times a second):
  AegirPoster (the Photos poster extension) aborts on an uncaught exception thrown in a FrontBoardServices
  serial-queue block, again and again (pw1: 6 crashes), each relaunch swapping poster/placeholder. The
  earlier work answered PLPrivacy "allowed" in topaz-inject (assetsd/AegirPoster, ad84f5d) because tccd
  did not see the private TCC entitlement (our AMFI stand-in) - a workaround; the cause to fix is the
  entitlement. Exception text: sweetscan=AegirPoster (not caught yet: it starts after mediaanalysisd).
- webbookmarksd crash loop (6 in 7 min, run lg1): uncaught exception in an XPC async reply handler
  (objc_terminate <- _dispatch_client_callout3 <- mach_msg_async_reply). Next: sweetscan=webbookmarksd.
  Run ph1 (sweetscan=webbookmarksd, idle 3 min): no crash - it comes with some UI action.
- 2026-11-28 (run ad1, userland 46094073971): lock screen after Power - first picture right
  (screenshots/ui_ad1_lock1.png); once the "swipe up to open" label fades, the bottom ~280 rows are
  redrawn in a flat band of the wrong shade, with a step at the camera button's left edge
  (ui_ad1_lock2.png): a partial redraw (CA's damage) drawn wrong, likely the same as the item below.
  No AegirPoster or webbookmarksd crash in that run (Safari opened, lock/unlock); widget and poster
  extensions still die of "extension check-in timeout" at boot (ScreenTimeWidget, PhotosReliveWidget,
  LockScreenPeople).
- Bottom-of-screen flicker: a stale picture of the search keyboard in App Library frames (user video);
  also Settings overscroll and the switcher. preserve copies are right (pl1), source unknown.
- App switcher: left cards purple (not glzero). Injected swipes do not open the switcher even with
  xnu 1159 lv:swipe HOLD (ph1): the user's finger needed for checks.
- (was) App switcher: left cards purple (not glzero). 2 preserve copies into never-shown display-sized
  targets (2->95, 2->109) - check whether these are the cards' snapshots.
- BT headset: bluetoothd crashes in the A2DP Skywalk pipe (BT-PLAN).
- 2026-12-06, PhotosPosterProvider abort loop in some runs (jh1 18, aiA1 19, pmM 8 launches, each a crash): NeutrinoCore
  -[NUDevice_iOS initWithName:] asserts "Failed to obtain default Metal device" (+[NUFactory sharedFactory]). In
  most runs (bf1, bf2, th3, sy1, rw3) it starts once and does not ask, so the trigger is something else; with
  lv_metal_procs=...,PhotosPosterProvider (run mp1) no crash either. Not changed.
- 2026-12-06/07, SpringBoard exit(1) at unlock (black screen + spinner): FIXED in xnu 1289. It was SQLITE_FULL,
  not SQLITE_CORRUPT: the crash return address sits after `bl exit` of -[_PASSqliteDefaultErrorHandler
  _handle_SQLITE_FULL:...] ("Exiting due to SQLITE_FULL error"), so it symbolicates to the next function. The HFS
  image is 16 GiB (mkiosroot.sh) in the 52 GiB userdata partition; every boot logged "set VeryLowDisk ...
  freeblks:34000-85000, dangerlimit:131072" and the crashes sat at the low points (pmM, rw1, wi1). 1289 grows the
  root volume to the partition with hfs_extendfs once it is read-write (run hg1: 16384 -> 52087 MiB, 9.1 M of 13.3 M
  blocks free, VeryLowDisk cleared; hg2 boots clean). The 1283 sync before lv:fastboot stays (right anyway).

## Clean up first

1. **Bluetooth RX try stack** 1106 (forced stale), 1107 (IMR RXSTALE), 1109 (20 us poll), 1112 (IPR
   RXSTALE_LAST), 1090 (IBS/no-CTS tries), 1089's 1 s dump: none fixed the lost tail. Revert to the 1105
   receive path, keep 1108 only if the real fix needs it, keep 1110/1111 behind a `bt_diag=` boot-arg.
   1109's busy-poll works against the 1-2 % idle goal.
2. **Wi-Fi leftovers**: 1056 MSA zeroing ("no change", every boot), 1081/1082 persist ext4 reader
   (no MAC file there; NV 4678 is the source), 1054 rails readback on by default.
3. **Default-on logs**: `qmux_log` default 1500 (QMI identifiers in the log), 1059, 1100, touch
   report log, 1008 boot memcpy, sampler: make them opt-in boot-args.
4. **iOS image workarounds**: retest `StartRecorderServer` (GPU exists now), restore `_PanicOnCrash`
   and SpringBoard watchdogs once the crash-loops are gone, `VirtualAudio.plugin` with audio,
   `BT_HCI_TRANSPORT` once the Skywalk control exists; move `OS_ACTIVITY_DT_MODE` to test runs only.
5. **Inactive GPU/display tries**: 1029 arena (296 lines), 1028/1030/1034 vsync knobs, 1013
   `lavender_gpu_cp()` and lv_gpu stages 1-6/9: remove or fold into one diag file; keep 1026 for DVFS.
   Also track 1047 (`lv_serror=1`): find the SError source instead of recording it.

## Cleanup done

- **1138** (mk_cleanup1.py; runs c1138/h1139: Wi-Fi MAC from NV, modem, BT, audio up): 1056 MSA zeroing and the 1081/1082 persist
  ext4 reader removed; opt-in now: `modem_wlrails=1` (1054 rails readback), `qmux_log=N` (default 0),
  `abp_log=1` (1059 call log; `abp=1` keeps the power hook), `sweettouchdiag=N` (default 0),
  `lv_ddr_bench=1` (1008 memcpy; also with `lv_ddr_khz`), `sweetsample=NAMES` (sampler off without it).
  BT RX tries were already cleaned in 1114.

## No-result log (kept up to date, newest last)

Every patch that did not bring the result it was made for, with what became of it. Rule: once the
real fix is found, such patches are taken out (or put behind a boot-arg) in a cleanup patch.

| Patch | Area | Meant to | Result | Now |
|---|---|---|---|---|
| 1026, 1028, 1029, 1030, 1034 | GPU | 600 MHz / vsync / surface arena tries | no gain | off unless boot-arg; 1026 kept for DVFS |
| 1056 | Wi-Fi | zero the MSA region before WLAN firmware | no change | removed in 1138 |
| 1081, 1082 | Wi-Fi | MAC from persist file | file absent (MAC comes from NV 4678, 1083) | removed in 1138 (persist no longer read) |
| 1089 | BT | 1 s raw dump after firmware | diagnostic only | removed in 1114 |
| 1090 | BT | HCI_Reset retries (again / IBS 0xFD / no CTS) | not needed after NVM fix 1092 | removed in 1114 |
| 1091 | BT | NVM layout log | diagnostic only | removed (1092) |
| 1102 | BT | vendor answers + 8 zero bytes | broke 0xFCE9 | replaced by 1103/1115 |
| 1106 | BT | FORCE_STALE after 5 ms idle, stuck-packet drop | no effect (drop kept as guard) | FORCE_STALE removed in 1114 |
| 1107 | BT | IMR RXSTALE | no effect alone | kept (as Linux msm_serial) |
| 1108 | BT | partial word read by count at stale | no effect alone | kept (part of the working path) |
| 1109 | BT | 20 us polling after traffic | no effect, CPU cost | removed in 1114 |
| 1110, 1111 | BT | stale / register logs | diagnostic only (found the cause) | removed in 1114 |
| 1112 | BT | IPR RXSTALE_LAST | no effect alone; real fix was 1113 | kept (as Linux msm_serial; not proven needed) |
| 1116 (SPMI part) | audio | read PM660L codec ids at SID 3 over the SPMI observer | hung the system | behind audio_spmi=1 (1117) |
| 1126 (SMMU part) | audio | LPASS SMMU S2CR bypass for SID 1 | hypervisor turned it into fault (0x20000); first ADSP buffer access hung the phone | replaced by a context bank with M=0 (1127) |
| 1130 | audio | clean tone buffers from CPU cache (dc civac) | SD0 still low in that run; data seen in a later run (t6) - cache not proven the cause | kept (needed for DMA anyway) |
| boot-arg glgmem=1 | GPU | GMEM tiling instead of sysmem for fps (run fgmem, 1139) | screen flickered on the side swipe (user) | rejected: picture quality |
| 1124-1129 (amp part) | audio | mainline MAX98927 init/enable (0x3A, 0xFF) | chip is a MAX98937: wrong map, GLOBAL_EN never held | replaced by the MAX98937 table in 1133 |
| 1147 | GPU/CPU | `lv_kmsg_sig=0`: no SHA-256 kmsg signatures | backboardd 17.8-18.7 ms CPU a frame either way (cpuframe ks0b/ks0c vs ks1b/ks1c) | default on; remove in the next cleanup |
| userland -O2 | GPU/CPU | eagl.c built -O2 instead of -O1 | GPU hangs, wrong textures, UI stalls (st1, gs0, ka, nz1, pf3, pf6) | reverted to -O1 |
| patch_solid.py, patch_imageof.py | GPU/CPU | glsolid and an image_of index | no change in backboardd ms a frame | removed (userland 45999741177) |
| 1157 | display | sweetfb_gpucopy=1: GPU frames copied by the CPU into our flip buffer (test of "iOS draws into the scanned buffer") | the copy from write-combined GPU memory is far too slow: frames stalled, black screen (gc1) | test inconclusive; remove in the next cleanup |
| glenv=FD_MESA_DEBUG=sysmem,ttile | GPU | tiled textures in Mesa to cut texture reads (run x1, 2026-11-28) | picture broken (user), texture misses 34 % against 23-25 % | rejected: picture quality |
| glpreserve=2 (patch_damage.py) | GPU | copy only the box the other display surface lacks | first version: no gain, orange/pink bands on the home screen (user video 23-56-56) | opt-in only; to remove or redo |
| glinuse=MS (patch_damage.py) | display | wait until the panel lets the display surface go | cured the tremble, Settings 50 -> 33 fps | superseded by scanout surfaces (xnu 1167, patch_scanout.py) |
| patch_swaphook.py | GPU | copy a display frame out once, at CA's swap: libtopaz-inject interposes IOMobileFramebufferSwapBegin (userland 46084039497, bench aa1a) | the hook never ran (0 put off, no log line): dyld interposing does not reach calls between shared-cache libraries; Settings 43 fps against 50.5 | removed; replaced by patch_flushwho.py (glwho / glskip by call site) |
| patch_bbdfull.py | display | CA_DISABLE_DIRTY_REGIONS=1 for backboardd (stale keyboard band at the bottom of the App Library, user video 18-58-15) | draws a frame unchanged (26.1 -> 27.0): the variable does not change how CA renders here | removed |
| patch_scandamage.py | GPU | copy into a scanout surface only the boxes CA drew since its last frame (userland 46108278919, run ag1) | 100 % copied in every second: CA draws 143 of 159 frames with the scissor off over the whole surface (run ag2) | removed; the scissor-off copy kept in patch_canvas.py |
| xnu 1171 lv_smmu_impl=2/3 | GPU | write the GPU SMMU attach-impl-defs that differ from Linux (0x678c, 0x6794, 0x6960, 0x6b68), one by one with asm access (run ai2) | writes took (0x6b68 partly), no hang; memory wait 227 cyc as before, home 22.6 fps | removed; reads showed the other 8 already at Linux's values |
| patch_noflush.py glnoflush=1 | GPU | skip CA's mid-frame glFlush (the glskip calls, ~290 a second) so Mesa's batch is not cut (runs aj1, aj2) | sysmem: home 21.4 fps (same); with glgmem=1: home 16.3, Settings 33.4 (GMEM alone ai3: 15.3 / 32.9) - batches still split at every CA blur read | removed; GMEM stays rejected (slower, not only flicker) |
| 2026-11-30 | userland patch_sumoff (glsumoff=1) | diagnostic: sums off, seed only: slow home +2 fps (su1-su4) | removed; replaced by patch_sumevery (glsumevery=0 does the same) |
| 2026-11-30 | userland freedreno-glthread + osmesa-background (glenv=mesa_glthread=true) | the old crash found (OSMesa had no set_background_context: pc 0 on the glthread worker); with it glthread runs, but slow home 29.3 / fast 27.0 fps vs ~44 (gt2): syncs on every GL query | both removed |
| 2026-11-30 | userland patch_memopass (glmemopass=1, measuring) | home swipes: ~1500 offscreen passes/s (~35/frame, ~2 draws each); unchanged in place 2 %, same picture as any pass of the last frame ~11 % (~3 % of the pixels): skipping repeated offscreen passes is not worth it | removed |
| 2026-11-30 | userland freedreno-lvgmemsel (FD_LV_GMEM=DRAWS,KPX: big batches in GMEM, the rest sysmem) | 10,2500: ~10 batches/s tiled, 41.1; 6,2500: 46.5 / 45.2 / 39.0 vs 44.1 / 43.9 without; 6,500: 43.5 - no gain (the canvas comes in many small batches) | removed |
| 2026-12-01 | userland patch_gputime (glgputime=1, GL_TIME_ELAPSED per pass) | queries run but every result is 0 ns (fd5 time-elapsed: the counter it reads does not tick here); QUERY_RESULT_AVAILABLE never true with the threaded context | removed; per-pass GPU time still unknown |
| 2026-12-01 | xnu 1218 perfcntl (RBBM_PERFCTR_CNTL 0x464 = 1 after the GPU init; the init wrote 0x500) + patch_gputime per display frame | timer queries still 0 ns (gt7); frame boundary in eagl still per flush | both removed; per-pass GPU time needs Mesa query debugging (fd_acc_query with the threaded context) |
| 2026-12-06 | xnu 1266 cpuidle (lv_cpuidle, lv:idle): idle through PSCI CPU_SUSPEND core retention (power_state 2) instead of WFI | all 8 cores suspended, 0 refusals; on battery, screen off, A/B in one boot: 400 / 398 mA against 382 / 384 with WFI, cpu 8 -> 18 % | removed (power-collapse states would need GIC/timer restore and a broadcast timer) |
| 2026-12-09 | xnu 1344 cpuidle again, after the polling threads went to interrupts (1340, 1341), and only when the core's next timer is at least `lv_cpuidle_us` away (the way through the firmware costs ~0.2 ms of running core) | full system idle, screen off, 300 s each: always 756 mW against 665 with WFI (runs se2, se1); with the 20 ms threshold 690 against 663 (sf1, sf2: Silver cores 85-95 % of the time in the state, 0 refusals); 4 ms threshold 691 (sf3). The state costs power here in every variant | removed |
| 2026-12-09 | the SoC's watchdog (APSS WDT 0x17817000, `lv_wdog` seconds, petted by the metrics thread's heartbeat) as the way out of a whole-phone hang | petted: runs clean (wd1). Petting stopped (wd2, `lv_wdog_test`): no reset - at the expiry the firmware takes the event, one core never comes back (every thread sleeping on its timers stops: metrics, GPU governor), the rest of the phone runs on (the USB command still restarted it) | removed; the restart reason set ahead stayed (1348) |
| 2026-12-06 | xnu 1270 wlanidleps (lv_wlan_idleps): station power save on the created, not started vdev, as ath10k forces it | scans unchanged (21-23 networks); on battery, screen off, panel asleep: 866 / 875 mW on, 867 / 874 mW off (one off run 971 = outlier); Wi-Fi unjoined still ~116 mW (865 vs 749 with wifi=0) | removed |
| 2026-12-07 | xnu 1288 tries: why the modem DSP never sleeps once the WLAN firmware is in mission mode (RPM master stats, 1286; bisected with modem_wlfw 4/6/7, 1287: asleep up to wlan_cfg, awake from WLAN_MODE mission, also with wifi=0) | MPSS active ~98 % of the seconds with each: lv_wlan_vdevps (PS on the idle vdev, wi1), lv_wlan_pset1=0x350001 (POWER_COLLAPSE_ENABLE, wi2), lv_wlan_suspend (WMI_PDEV_SUSPEND after scan 1, wi6), modem_qdss=0 (wq1; the modem boots fine without the qdss vote) | knobs removed; kept: lv_wlan_nomission (wifi=0 skips mission: wi3 active 2 of 104 s). Open: mission + wifi=1 |
| 2026-12-07 | xnu 1298 wlanreorder (lv_wlan_reorder): host reorder per TID (window 64) before w_rx_native, as mac80211 does for ath10k | 11g link (1297): no QoS frames, seen 0; HT20+WMM link (1300, wf5): 3000+ QoS frames/s, ahead 0 held 0 - the firmware's in-order indications are already in order; TCP out-of-order 24-97/s remains (fast.com 30 Mbit/s) | removed |
| 2026-12-10 | xnu 1363 (first form) wlanstbc (lv_wlan_stbc): Rx STBC 1 stream in our HT Capabilities (the firmware's ht_cap_info has it, the router can send STBC) + WMI_TLV_PEER_STBC / WMI_RC_TX_STBC_FLAG for the peer, to raise the rate the router settles at | The router then sent every transmission to us with STBC, at the same rate: MCS 4.06 on average against 4.25 without, 31.0 against 34.4 Mbit/s (runs wb1210j / wb1210k, one each, same minutes). No gain: removed. |

## New open items (2026-11-27 night: cores and clocks, docs/HARDWARE.md "CPU clocks, voltages, sensors")

- **Gold runs 2208 MHz at the boot voltage (868 mV); stock would use 948 mV open loop for this chip.**
  Either raise the rail (which of PM660 S2/S3 is Gold, SPMI write ownership, APM threshold 872 mV and
  mem-acc level 3 for the top corner must be handled) or run what 868 mV carries by the stock table
  (1747 MHz, L 91: Settings -4..-6 %, home unchanged). `lv_gold_l=91` does the second today.
- **GPU clock is the fps limit** and 600 MHz hangs: the rail vote does not raise PM660L S3. Fix the rail
  first (read it back with LVPMIC), then 465/588/600 MHz, then DVFS ([[redmi-gpu-dvfs-planned]]).
- `gpu_mhz` (TopazAdreno, cosmetic on lavender) and `lv_gpu_mhz` (TopazRpm, the real one) are two names
  for one thing: make them one.
- No thermal control at all (stock: core limit 70 C, hotplug 105 C). With `lv_gold_set_l` a simple
  step-down above a limit is now possible.
- Battery: SweetBattery reports a static 100 % (topaz fuel-gauge addresses); the PM660 gauge is readable
  (0x41A0 V, 0x41A2 I). Under load on a PC port the battery drains (input limit 500 mA).
- backboardd / SpringBoard CPU does not scale with the core clock: profile the App Library scroll.
- (late night, corrects the two items above) GPU 600 MHz works with `lv_gpu_mhz=600`; the hangs were
  `gpu_mhz=600`. fps follow neither the CPU nor the GPU clock: find the common limit (memory, waits).
- Gold voltage, how stock does it:
  the rail is PM660 S2 (FT) + S3 (HF), S1 is Silver; their SPMI channels (53, 66, 27) belong to the
  application CPU, so we can write them; CPRh/OSM hardware does it in stock and is not reachable from
  EL1. Above 872 mV the array power mux must go from MX to APC first: mode register 0x179d0010 = 2,
  status 0x179d0018 & 0x1f == 3 (Silver: 0x179d0004 / 0x179d000c). Not done yet: set 872 mV, switch the
  APM, set 948 mV, then L 115 - with a temperature limit, since heat grows.
| glzero=0 (measurement) | GPU | no zero upload for new textures (an 11 MB upload for each full-size blur texture) (runs al2, control al3) | home 25.3 vs 25.0 fps, 31.2 vs 32.1 Mpx: noise | nothing changed; glzero stays on (picture) |
| BIMC QoS of the GPU port (read only) | GPU | DT mas-oxili: BIMC qport 1, qos-mode bypass - check whether the port throttles (lv:peek 0x0100c200.., run am1) | BKE_EN 0 (bypass already), PRIOLVL / RD / WR override 0, health 0; MODE 0x390 same as the CPU and MDP ports | not the ~800 ns; no patch |
| freedreno-pitch64.patch | GPU | imported IOSurfaces with a 64-byte pitch in sysmem (Mesa asked for 256) so icons/wallpapers are shared, not copied and summed (run ao1) | the refusals were the kernel's: with gpu_identity an IOSurface is shared only if physically contiguous, app surfaces are 16 KB pages; only 3 extra 1065x282 surfaces shared; home 24.5, Settings 51.1 (an1: 26.4 / 60.0) | removed; sharing app surfaces needs the SMMU to translate (gpu_identity=0) |
| xnu 1178 gpu-hwcg-kgsl | GPU | clock gating set up as KGSL does for A512 (SP input clock halted, RBBM_CLOCK_CNTL 0x55, while the table is written; ISDB_CNT 0x180 with gating off), to run gating again and cut the GPU's current for 647 MHz (run ck1, gpu_hwcg=1, governor 300 <-> 588) | GPU hang at fence 17 (recovered, rec 1/0), Settings 50.9 fps with 10.3 % late frames (gating off: 58.8-59.7, 3.7-6.8 %) | removed; gating still hangs - the block that hangs is unknown (bisect the table) |
| xnu 1180 lv_gpu_ctr / 1181 gpu-ctr-ungate | GPU | the LVG counters (UCHE / TP / SP / RB) off (1180), or read with TP and UCHE clocked (1181), to let TP gate together with UCHE (full mask 0x7ff) | without counters: cx1 clean, cx2 GPU hang (recovered, same signature as ck1: RBBM_STATUS 800001c1, IB1 rem 215). TP + UCHE gating hangs the GPU by itself; the counters are not the cause (reading them in a hang may turn it into a whole-phone freeze). TP gating showed no measurable gain (current, fps within noise). 1181 never ran. | removed; TP stays ungated (mask 0x7fd, 1179) |
| freedreno-glthread.patch + glenv=mesa_glthread=true | GPU / S5 | Mesa's glthread for backboardd (its GL front end is 26 % of CA's display thread, pg4): the freedreno cap map_unsynchronized_thread_safe and calloc'ed transfers for PIPE_MAP_THREAD_SAFE maps (cz3, userland 46191832037) | glthread started, backboardd crashed at once in a loop (sig 11, pc 0x0: a NULL function pointer, likely a GLES entry missing from glthread's marshal table that eagl calls); no UI | removed; would need the missing entry found (map lr to libOSMesa / eagl) |
| glenv=MESA_NO_ERROR=1 | GPU / S5 | Mesa without GL error checks on CA's display thread (cz1) | fast flicks 7.8 % ticks without a frame vs 8.1 % (cy1b): noise | not kept (boot-arg only, nothing to remove) |
| xnu 1185 gpu-submit-wfi | GPU | CP_WAIT_FOR_IDLE before each submission's IBs and CP_SET_RENDER_MODE 0 after them (as Linux a5xx_submit), against the hang at the WFI after Mesa's UCHE invalidate (runs hs1-hs4, lv_gpu_hi=647) | hangs in 2 of 4 boots (hs2: 1, recovery failed; hs3: 3, recovered) with the same signature (IB1 rem 231) | removed |
| xnu 1186 gpu-deep-recover | GPU | after a failed soft GPU recovery: GX GDSC collapse + clamp, then the boot bring-up again (lavender_gpu_bringup, cp_start); watchdog retries (run ds1, lv_gpu_deep_test=1, 647 MHz) | the power-off went through ("gx 0xa0222000 -> 0x222001 clamp 0x1"), the bring-up stopped right after "gfx BHS on" (before the GX BCR / AON reset / GDSC steps); the GPU thread hung with the locks, later the whole phone (keys) | removed; a GX power cycle needs the BHS / GDSC handshake understood first |
| xnu 1199 bsp (lv_bsp) | MODEM | the kernel plays Apple's BSP QMI service 0xe2 (GetManifestStatus 0xb004, GetBasebandStatus 0xe014) so CommCenter's baseband activation status reads activated (runs bsp1-bsp6) | answers accepted, "Baseband service ready:true" with a SIM, but registration stays emergency-only: CommCenter's gate wants the Apple-signed baseband activation ticket. User 2026-11-29: leave SOS, no CommCenter patch | kept, off by default (lv_bsp=0); remove at the final cleanup unless calls work comes back |
| userland patch_quietsum.py (glquiet=N) | GPU | a quiet IOSurface (sum unchanged 30 looks) added up every Nth frame instead of every 2nd. Runs q2a/q2b vs q4/q4a (2026-11-29): slow home 33.4 vs 34.7 fps, fast home equal - within the spread, and writes that leave the seed alone would show up to N frames late. Removed. |
| userland patch_sharetarget.py (glsharetarget) + lv_smmu_surf=3 | GPU | kernel-memory IOSurfaces (app windows, 1125x2436) shared with the GPU for reading instead of CPU-copied; GPU-written targets kept on the copy path until the panel shows them (switcher cards right). Runs st0/st2 (app opens, 2026-11-30): gaps >100 ms 17 vs 16, longest ~395 ms both; slow home 43.5-45.9 either way. No gain: removed. lv_smmu_surf stays 2. |
| userland patch_attachblit.py (glattachblit) | GPU | a mirrored target attached got the surface's pixels by a GPU blit instead of eagl's CPU sum + upload. With the display's own (lv-pool) surfaces too the screen stopped after 3 s (gw4); snapshots only (gw5): long frames 24 vs 16, panel gaps >= 100 ms 9 vs 13 (gw3) - no clear gain, the remaining attach uploads are other surfaces. Removed. |
| userland patch_scandirect.py (glscan=2/3) + patch_scanshot.py + mesa osmesa-ubwc-scanout.patch + xnu 1219 scanout-ubwc / 1220 shot-ubwc | GPU / display | canvas = one of four scanout surfaces in turn (no canvas -> scanout copy; last frame copied in only for frames whose first draw is not base-free: 18 %), glscan=3 with UBWC scanout surfaces fetched compressed by VIG0 and an eagl thread for lv:shot's linear copy. Runs sd1, sb0-sb3x, ss2/ss3 (2026-12-01): slow home glscan=2 ~42-43 (= base), glscan=3 37-38 (-10 %), GPU 92 % either way; switcher bands in the first try (framebuffers not re-pointed) fixed before measuring. No gain: all removed. |
| userland patch_memogroup.py (glmemo_group=1) | GPU | GL trace tr3 (slow home): each frame starts with the wallpaper, incl. an offscreen group 1082x1226 (4 draws, ~5 Mpx of ~18) whose only reader is a prefix entry memo leaves out. Offscreen draws/clears inside the left-out prefix were recorded with their target and drawn only when needed (stale textures, materialise on read/write). Runs mg1-mg7 (2026-12-01): first COW pool-full early replays every frame; then mismatches at the entry reading the dock/material passes (their content follows the canvas); restricted to targets cleared whole from inputs not written this frame: still materialised ~every frame, Mpx/frame 22.8 vs 18.2, slow home 42.4 vs 43.2. No gain: removed. |
| userland mesa freedreno-lvuche.patch (FD_LV_UCHE=0) | GPU | no UCHE invalidate at each a5xx batch start (~50 a home frame), to measure what they cost. Runs uc0/uc0b/uct (2026-12-01): slow home 39.3 / 39.6 (bench could not confirm the unlock), stale-cache garbage in the switcher (text, Safari icon). No gain even as an upper bound: removed. |
| userland mesa freedreno-lvhbb.patch (FD_A5XX_HBB) + lv_gpu_hbb=1 | GPU | bank bit 14 (vendor DT) instead of 15 for tiled / UBWC layouts. Runs hb1/hb2 (2026-12-01): slow home 53.4 vs 53.8, fast 51.9 vs 45.2 (noisy). No gain: removed. |
| userland patch_scanubwc.py (glscanubwc=1) + mesa osmesa-ubwc-scanout + xnu 1219/1220 (second try) | display | canvas kept as is (own UBWC), the copy out into UBWC scanout surfaces fetched compressed by VIG0 (lv:shot via the eagl thread). Runs su5/su6 (2026-12-01, kernel run-46588417023, userland 46588416221): slow home 47.7 vs 49.6, GPU busy 92 vs 81 %. Writing into imported GPU-pool memory costs the GPU more than its own buffers (also in glscan=3). No gain: removed. Open: GPU write speed into the pool region (0xA1000000..) vs ordinary RAM. |
| xnu 1219 cpuctlr (lv_ctlr=1: read CPUACTLR_EL1 / CPUECTLR_EL1 on every core) | CPU | to see the A73/A53 prefetch settings (kernel memcpy only 1.5-2.5 GB/s). Run ct1 (2026-12-01): the boot stopped at auearlyboot, the phone hung (no fastboot by itself) - EL1 may not read these registers here. Removed; prefetch settings stay unknown. |
| userland patch_zeroclear.py (glzero=2) | GPU | big empty textures (>= 256x256 RGBA/BGRA) zeroed by a GPU clear instead of an upload of zeros. Scenes sc1/sc2 (App Library, switcher, Notification / Control Center, 2026-12-01): 37.2 / 38.8 / 28.4 / 41.1 vs 36.0 / 36.9 / 31.9 / 39.9 fps - within the spread; on the home screen an empty texture is made about once in 80 flushes. Removed. The scene script (scratchpad scenes.ps1, lv:mark-NAME markers) is too noisy for 5-10 % (same scene 36-51 fps). |
| userland patch_scopy.py (glscopy=1) | GPU | a steady shown (shared) IOSurface sampled from a compressed copy around each draw. Runs sk1/sk0 (2026-12-01): never triggered - the switcher card snapshots (787x1705 BGRA) are not shared surfaces but CPU-refilled copies (already UBWC with the upload patch); switcher 33.2 / 32.0 vs 31.6 / 31.2. Removed. GMEM with UBWC (glgmem=1 + FD_A5XX_UBWC_GMEM=1, gm1): 7 fps then no frames. |
| userland patch_midflush.py (glmidflush=N) | GPU | the library glFlush every N CoreAnimation draws, so the GPU starts the frame while CA builds it (switcher: one glFlush a frame, CPU and GPU in series). Long switcher runs (swtrace, 2026-12-01): 37.2 (N=16) / 35.9 (N=8) vs 31.9; but the blur bench switcher 31.2 / 31.5 (unchanged), home 55.4 / 52.3 (unchanged). Not a reliable gain: removed. |
| userland mesa freedreno-lvshadercache.patch + patch_shadercache.py + -Dshader-cache=enabled | GPU / app open | ir3 on-disk shader cache keyed by LC_UUID, MESA_SHADER_CACHE_DIR=/private/var/tmp/lv-shaders (writable for backboardd). App-open runs sc1o (cache filling) / sc2o (second boot) vs ao1b: long gl frames > 50 ms without uploads 6 / 3 vs 3; late frames 7.8 / 7.1 % vs 8.1 %. No gain shown: removed. Built fine with zlib on the iOS SDK. |
| xnu boot-arg serial=0 (test) | CPU | uart_putc_options showed in backboardd kernel stacks; serial=0 vs 3 (se0b/se0h): applib 40.6 / 35.4, switcher 32.5 / 32.4, home 55.4 / 49.4 - unchanged. serial=3 stays. |
| re-test after xnu 1219 (no idle flush): glmidflush=16, glscan=2, 25 daemons on Silver, wfi=0 | GPU / CPU | kernel run-46647655296, userland 46655310918 (2026-12-01): base applib 46-48 / switcher 51-53 / home 57.4 / fast 57.6; glmidflush=16 49-50 / 52 / 58.7 / 53.6 (noise); glscan=2 42-43 / 37 / 52.9 (worse); lv_mix_tset=0x1ffffff applib 57.3-57.6, home 58.2 (+), but app opens: worst gap 341-382 vs 177-292 ms (kept 7 daemons); wfi=0 now worse (switcher 45-46). glmidflush / glscan removed again. |
| userland mesa freedreno-lvpitch64.patch (FD_LV_PITCH64) | GPU / app open | a5xx imports IOSurfaces with 64-byte (not 256-byte) rows; batches drawing into them in sysmem. On xnu 1220 (2026-12-01, userland 46681319668): the 1125x1905 bpr 4544 and some 1326x1326 bpr 5312 copies went away (430 -> 400), but app-open slow seconds 15 / 2 vs 8 / 9 without it (noise), 87x87 bpr 384 still refused elsewhere. No gain shown: removed. |
| xnu 1221 mk_gpurail.py (lv_gpu_rail_dyn) | GPU / power | GX (smpb 3) and CX (rwcx 0) votes down to 0x80 after 1 s at 300 MHz, up to 0x180 (3 ms settle) before a step up. Runs rd1 / rd0 (2026-12-01, kernel run-46695549557): votes acked, rail low 100 % of idle, but PM660L S3 stays 856-860 mV either way - CX is held up by the pinned DDR clock (lv_ddr_khz=1804800), not by the GPU. No power to gain: removed. |
| boot-arg glgmem=1 (re-test on xnu 1220) | GPU | GMEM tiles instead of sysmem, after UBWC and the idle no-flush (run gmb, 2026-12-01): App Library 53.0 fps, then the GPU hung in the app switcher (no frames, GPU 100 %). Still rejected. |
| userland mesa freedreno-lva512gmem.patch (glgmem=1 fix) | GPU | GMEM tiles on the A512, 2026-12-01. glgmem=1 hung the GPU in the app switcher (SMMU translation faults at FAR 0x0 / 0x40, the same IB point each time: runs gmb, gnb (nobin), gnl (nolrz), gh1). With the IB dump behind the SMMU (xnu 1221) the hanging batch was a tile restore (mem->gmem blit, RESOLVE_CNTL_3 0, RB_CNTL BYPASS). The blob's RB_CCU_CNTL 0x2010f080 + bins in the first 240 KB alone did not help (cc1); GMEM only for batches without a restore (FD_LV_GMEM_NORESTORE) ran clean, picture right (nr1). But against sysmem with the same userland: App Library 51.8 / 51.1 vs 54.0 / 50.8, switcher 53.2 / 53.6 vs 53.2 / 52.6, home 57.1 / 59.8 vs 59.4, Mpx/frame the same - almost every CoreAnimation batch restores, so little goes GMEM. No gain: removed. The restore hang itself is not understood. |
| xnu 1224 first try (mk_unlockclean.py cleaning every kernel surface at write unlock) | GPU / cache | meant to push CPU-drawn pixels to memory before the GPU reads them; in run wc1 (2026-12-02) the lock screen never came and AegirPoster aborted in a loop - but AegirPoster's abort (NSInvalidArgumentException in its Metal renderer, GPU-PLAN 2026-11-28) is older, so the clean is not proven guilty; cleaning surfaces the GPU draws into can still write stale CPU lines over GPU output. Replaced by 1224 zero flush at creation + 1225 unlock clean only for surfaces the GPU never drew into. |
| xnu 1228 mk_unlockclean2.py (write-unlock clean for GPU-drawn and wrapped surfaces too) | GPU / cache | meant for the dark navy box behind the lock screen's network indicator (user, run mtb). The box is in the GL frame (screenshots nb4, nc5), only in the first frame after the screen wakes, gone within a second. With 1228: still there (nc5, 1 of 6 boots). glsumevery=1 glsumwho=1: 0 of 6 boots, but sumwho found no surface changed without its seed, so likely chance. Removed; open (GPU-PLAN). |
| LVMetal sublayer show / lv-gpuw seed bump / eagl patch_seedtarget.py (glseedtarget) | Metal | meant to put the frames Pride presents on screen (2026-12-03, runs prem-prey); the render server never attached an LVMetal surface with or without them, and the visible Pride editor picture is CoreAnimation's own (run prex2). Removed in commit 50aeb6f. |
| eagl patch_snapwrote.py (lv-gpuw on targets copied to memory) | GPU / cache | meant for the poster gallery's black previews (2026-12-03, run glh): the scene snapshots the render server draws hold their colours (glsnaplog=1), the previews stayed black with the value too. Removed. |
| LVMetal lv_pbdiag=2 (hooks in PaperBoardUI: scene snapshot, compositors, fake blur, snapshot URLs) | Metal | diagnostic for the switcher's purple cards (2026-12-03, runs ase-asi): showed the scene snapshot right and the CPU blur's input ff00ff, which led to ImageIO's texture layout (METAL-PLAN). Two tries of it killed SpringBoard (hooks that retained non-objects: block arguments typed id, -_snapshot taken for a getter). Removed after the fix. |
| eagl patch_vcmlayer.py (glvcmsize) | GPU / vibrancy | meant for the lock-screen status-bar boxes (2026-12-04, kx90-kx97): chose picture vs copy for vcm by the layer texture's size (quarter of the screen, then 16x its box, then 1/16 of the screen); each threshold missed a case (kx90 box, kx95 black half of the status bar). The cause was the picture path itself: the lock screen's vcm layer is a mask, not a picture. Replaced by the copy for every vcm draw (patch_vibrantcopy.py default). |
| Mesa freedreno-a5xx-ubwcccu.patch (RB_CCU_CNTL 0x08000000 for BYPASS, FD_A5XX_CCU_BYPASS) | GPU / UBWC | meant for the dotted diagonal on home swipes (2026-12-05): the line goes with FD_A5XX_UBWC=0, but the blob's colour-cache offset did not remove it (film4, user video check). Removed. glmemo=0 did not remove it either (film5). |
| Mesa FD_A5XX_UBWC_MAXPIX / _SKIP / _LOG / _BLEND, two-triangle UBWC blits (FD_A5XX_UBWC_QUAD) | GPU / UBWC | tries and diagnostics for the dotted diagonal on home swipes (2026-12-05): size limits and size windows (all sizes up to 1125x2436 showed it), no blending into compressed targets, util_blitter's quad split in two draws with a CCU write-back between: none removed it. Cause and fix: uploaded textures drawn into (UBWC-A5XX.md section 11). Removed. |
| Mesa ubwcupload: compress an uploaded texture again after it was drawn into (fd_resource_lv_recompress in fd_set_sampler_views) | GPU / UBWC | meant to win back the 12 fps the swipe-seam fix costs (2026-12-05): backboardd crashed at the first recompress of a 1125x2436 canvas (SIGBUS in the next refill), with or without a once-only limit (runs seamrc, seamrc2). Removed; open in UBWC-A5XX.md section 11. |
| Mesa freedreno-a5xx-ubwcfini.patch (FD_A5XX_FINI 1-4, FD_A5XX_BUFINFO, FD_A5XX_SPCORES, FD_A5XX_SPLIT) | GPU / UBWC | tries for the dotted diagonal on home swipes (2026-12-05): the end of a BYPASS pass as the blob ends it (CACHE_FLUSH_TS, UCHE invalidate, WFI), RB_MRT_BUF_INFO 0x1000, one SP core, 6-corner draws into UBWC targets as two draws with a colour-cache write-back between. None removed it (runs sq-fini1b: 26 frames held, sq-buf, sq-split, sq-cores); FINI=1 cut the frame rate to a seventh. Removed. The cause was a read of the target by its own draw (UBWC-A5XX.md 11). |
| Mesa ubwcupload: an uploaded UBWC texture bound as a colour buffer goes linear (FD_A5XX_UBWC_UPLOAD_RT) | GPU / UBWC | first fix of the dotted diagonal (2026-12-05, userland 47494218095): the line went, slow home swipes 54 -> 42 fps - it took every offscreen target and the canvases off UBWC. Replaced by freedreno-a5xx-ubwcloop.patch (53.2 fps, no line); removed. |
| eagl patch_scanexcl.py (glscanx), patch_scandetach.py (glscandet), patch_scantri.py (glscantri), patch_scaninuse.py, patch_seamcheck.py (glseam) | GPU / scan-out | tries and diagnostics for the dotted diagonal on home swipes (2026-12-04/05), from the theory that the copy of a frame into its scanout surface raced the panel or left its quad's diagonal unwritten: a scanout surface another display surface names passed over, the surface detached after the copy, the copy as one triangle, IOSurfaceIsInUse counts, a detector reading each frame along the wallpaper quad's diagonal. The cause was draws that read their own UBWC target (UBWC-A5XX.md 11). With all of them off: 0 frames with the line, same fps (runs co1/co2, sqoff). Removed. |
| xnu 1258-1259 scan race counter (lv_scanrace, LV SCANRACE lines), 1260 present lock (sweetfb_plock) | Display / GPU | tries for the dotted diagonal on home swipes (2026-12-04): counted GPU submissions that name a surface the panel holds or shows (it cannot tell a read from a write, and counts the same with the eagl tries on), and made present() and the handover of the holds one thread at a time. Not the cause (UBWC-A5XX.md 11); with sweetfb_plock=0 lv_scanrace=0 nothing changed (runs co1/co2, sqoff). Removed. |
| eagl patch_memo.py glmemolazy (draws into CoreAnimation's own textures inside the cached start put off) | GPU / frame cache | try for home-swipe fps (2026-12-05, userland 47527795520): the wallpaper group (~2.5 Mpx blended a frame) is drawn every frame for a picture the cache holds. It never fired (put off 0): those draws come with program 0 (CoreAnimation functions through eagl's own programs), which memo_replayable() refuses. Making them recordable needs the function values and matrix replayed through plain_draw_begin(). Reverted. |
| xnu 1292 SMGR REPORT (msg 0x05) for prox/light, a second QRTR port for the light/prox reports, retry timer for refused BUFFERING adds | Sensors | tries for light/prox data next to the motion reports (2026-12-07, runs pwc0-pwh): SMGR refused periodic REPORT next to BUFFERING reports, a separate client port and retries up to 30 s were refused the same way. Also tried (runs pwi0-pwi3): light/prox before accel (acked, silent), deleting accel and re-adding it with them, and a 500 ms pause with the motion sensors off (lv_sns_lpgap): all refused. SMGR takes them only in the client's first burst right behind an accel add, so they now start there and stay on (lv_sns_lphz). Removed; the retry stays for real NAKs. |
| PROX_LIGHT (sensor 40) sometimes missing from SMGR's sensor list | Sensors | 2026-12-07 (runs pwf2, pwf3, pwi4): the ADSP left the stk3x3x out of ALL_SENSOR_INFO on 3 of ~17 boots. Worked around: xnu 1292 asks again every second (up to 10 times) and holds the first burst until it is there; why the ADSP misses it is open. |
| xnu 1296 lv:wait NAME | DIAG | 2026-12-07: per thread of a process the wait, its turnstile chain to the owner and a user backtrace. Stackshot's kdp_ helpers and ip_get_receiver panic/assert outside the debugger, so it reads the turnstiles and the port's receiver without locks (values may be stale). Diagnostics only. |
| eagl patch_pixeltrace.py (gltrace_pixel=X,Y, gltrace_punch=N[,K[,S]]; shader texts a line a write) | DIAG | 2026-12-08: which draw changes one display pixel (a read-back per draw, slow), and a full GL trace after a rounded layer's corner cut. Found the long-press menu's black corners (patch_coordarg.py). Diagnostics only; off unless the boot-args are given. |
| Settings' Privacy & Security page never opens | FairPlay | 2026-12-07 (lv:wait, run gp13): Preferences -> passd -> locationd -> locationd's main queue in a FairPlay MIG call to fairplayd.H2 (no FairPlayIOKit driver). Same cause as the Planetarium poster (METAL-PLAN). Location Services cannot be switched on, so GPS (xnu 1293/1295) cannot be tried end to end. FairPlay is DRM: no stand-in. |
| eagl patch_lub.py: CoreAnimation function 66 ("lub") drawn as a multiply by its colour (blend zero, source colour) | GPU | 2026-12-08 (runs ul2, lb1): the window server ends every frame with a full-screen "lub", colour 1 1 1 1, and before the display goes off one with 0 0 0 1 (the fade to black, numbers .05 1 1). eagl leaves out every draw with no program and no texture; drawing lub did not take the stale bright frame away on waking (lb1), xnu 1310 did. Removed (userland 47959641501 had it, gllub=0 off). |
| xnu mk_wakeboost.py (1311): lv_cpu_touch() on display on, the Gold clock at the top step for 1.5 s | Display | 2026-12-08 (run wb1, kernel run-47967989079): on waking, iOS holds its first frame (wallpaper with the colour matrix at 0, a black background) ~200 ms before the animation starts. The guess was a slow Gold clock (1113 MHz). With the boost the gap stayed ~200 ms: backboardd, SpringBoard and CollectionsPoster all sit waiting in that time, a designed delay, not CPU work. Removed (lv_wakeboost=0 was the switch). |
| xnu mk_emmcthrottle.py (1314): the eMMC disk answered DKIOCGETTHROTTLEMASK (1) and DKIOCISSOLIDSTATE, so spec_strategy tracked I/O tiers and throttled background I/O | Storage | 2026-12-08 (kernel run-47980261168, 3 boots each way th/tf): the lock-screen wallpaper (CollectionsPoster exec) came later with throttling, at 26-27 s after the first LVM line or past the window, against 22-25 s without. The card stayed busy longer (17-23 s against 13-18 s). Removed (lv_emmc_throttle=0 was the switch). |
| eagl patch_sidevrb.py (glsidevrb): a group's side (plates) taken along into the variable blur's picture and laid under "vrb" (function 39); later also function 26 | GPU | 2026-12-10 (runs al1210a-c): App Library tiles cut under the search field while the page moved. Two tries (commits 719b791, eefffe0 + 02508b1) left the cut: the plates must go under what CoreAnimation draws behind the group's content, which patch_sideunder.py does (userland 48624275006). Removed in 08bdcc2 (glsidevrb=0 was the switch). |
| Photos widget lighter than the rest while the app switcher opens | iOS | 2026-12-11 (runs pw1211o/p, gltrace_place on the widget): the widget is a white fill, a grey fill and its picture; CoreAnimation fades each layer by itself (colour 0.57-0.69 on every draw, no offscreen group), so the white shows through (158 against 121). Fills are a plain colour program, glcanvas=0 the same. CoreAnimation's own choice, not a port defect; nothing changed. |
| xnu mk_m2sp420.py (1431): the scaler advertised and wrote 'p420' (packed 10-bit 4:2:0) for the video preview | Camera | 2026-12-14 (runs cf1214i on): VideoToolbox still rotated the preview in software, no p420 transfer reached the scaler. No effect: removed. 2026-12-15: the missing key was kSurfaceAcceleratorCapabilitiesColorManager (the colour changes 709 -> P3); done in 1458. |
| VFE0 power domain off between camera sessions | Camera | 2026-12-14 (runs cf1214zn-zp): after the domain was off once, the next session got only VFE bus overflows; re-writing the VFE SMMU entries did not help. xnu 1438 keeps the domain up (lv_cam_vfe_off=1: old way). Which VFE state is lost is not known. |
| mediaserverd SIGSEGV after a rear photo | Camera | 2026-12-14 (run cf1214zx, once in ~25 photos): pc 0x10f347614 outside the shared cache, libOSMesa and LVMetal; registers hold pixel-format constants (65535, 1023, 255 as floats). xnu 1444 names the file in the CRASH img lines when it happens again. |
| xnu mk_m2sp420.py (1445): M2S advertised and wrote p420 for the time-lapse preview rotation | Camera | 2026-12-14: the time-lapse preview "failure" (-12219 from VTPixelRotationSession, blurred preview) only happened with sweetstderr=mediase; without it the preview works (runs md1214b/e/f) and no p420 transfer reached the scaler. Removed. 2026-12-15: wrong - the preview stood still without sweetstderr too (screenshots identical to the pixel); fixed by 1458. |
| userland LVAFTrace.m (DIAG): method hooks on BWFigVideoCaptureDevice in mediaserverd (lv_aftrace=1) printing the AF processor state | Camera | 2026-12-14 (runs af1214c-e): showed the focus command capability flags off; the cause was fixed in xnu 1450. Removed (diagnostic only). |
| xnu mk_ispgpu.py (1454) + userland LVIspGPU.m / lvmtl_isp_convert: the camera's raw-to-4:2:0 conversion as a compute shader in mediaserverd (lv_isp_gpu=1 waited for in the tick, =2 one tick later) | Camera | 2026-12-15 (runs gp1214a-gp1215h): pictures right and the kernel's CPU 120 -> 50 % at 30 frames/s, but with the camera UI up a job waits 10-35 ms behind backboardd in the GPU's one ring: <= ~30 frames/s, slower than the CPU bands (~95) the slo-mo needs. Tables through the texture cache (SSBO loads are uncached: 18-60 ms) and 4x2 blocks got the shader itself to 7-12 ms. Removed. |
| xnu mk_actstep.py (1457 first version): the AF's lens moved by lv_act_slew codes a pass and came to a code from below (lv_act_hyst dip) | Camera | 2026-12-15 (runs af1215g-p): "Slo-mo out of focus" was the frozen preview, not the lens; only the DW9800 busy wait stayed (1457 mk_actwait.py). Removed. |
| xnu mk_actdiag.py (1458 DIAG): a line for each lens move and the actuator's registers read back (lv_act_log), AF sharpness line | Camera | 2026-12-15: found the DW9800 dropping codes while busy. Removed. |
| xnu mk_m2sfmt.py (1459 DIAG): M2S named the surfaces it refused (lv_m2s_bad) | Camera | 2026-12-15: nothing reached the scaler (VideoToolbox refused before). Removed. |
| userland LVMetal.m (DIAG): the Preview Scaler's input colour tags (lv_camdiag=2) | Camera | 2026-12-15: Video frames tagged 709/709/709, Photo P3/709/601. Reverted; the per-node buffer counts (lv_camdiag=2) stay. |
| xnu mk_jpegbt.py (1460 DIAG): the user backtrace of each JPEG encode request (lv_jpeg_bt) | Camera | 2026-12-15: the caller is BWIrisStagingNode (Live Photo intermediate JPEGs). Removed. |
| xnu mk_waitpri.py (1462 DIAG): lv:wait printed each thread's priority and scheduling mode | Camera | 2026-12-15: camera threads 56-63, backboardd's render thread 54. Removed. |
| xnu 1460 strip workers at the kernel's priority 81 (first try) | Camera | 2026-12-15: Photo preview 3 frames a second; ordinary priority (lv_jpeg_pri=31) did not fix that either: the cause was backboardd's plane copies (glplanes). |
| xnu mk_vencdump.py (1467 DIAG): the first recording's HEVC stream and input picture 30 to the host in 1 MB contiguous chunks (lv_venc_dump, lv:encdump B/P K, tools/steps.py "blob") | Camera | 2026-12-15: found Venus' VBR swinging to its maximum QP (PSNR ~23 dB); with iOS's QP range 26-27 dB and clean pictures. Removed (steps.py "blob" kept). A single 8-12 MB contiguous buffer is not to be had after boot. |
| xnu 1467 first try: SESSION_QP_RANGE as 0x2005009 | Camera | 2026-12-15: the firmware stopped answering (GET buffer requirements unanswered); the property is 0x2005008. |
| xnu mk_micdump.py (1468 DIAG): the samples iOS's mic stream gets, to the host (lv_mic_dump, lv:micdump K) | Audio | 2026-12-15 (movie hiss report): 24 s at 44.1 kHz, no gaps, no zero runs, no periodic jumps, DC -1; quiet room ~-73 dBFS. Removed. |
| xnu mk_micbias.py (1469): mic bias at the stock 1.8 V instead of 2.6 V (lv_mic_bias_mv) | Audio | 2026-12-15: noise spectrum the same within 1 dB at 1.8 and 2.6 V (runs mb1215a/b): not the hiss. Removed. |
