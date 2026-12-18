# One Android session: what to capture (so Android is installed only once)

The user allows wiping the iOS install (userdata) to boot the phone's MIUI with root, measure, and put iOS back
(2026-11-29). iOS comes back with `tools/wsl/mkroot.sh` (IPSW in downloads/ipsw) + `fastboot flash userdata`.
Never write modemst1/2, fsg, fsc, persist; dumps stay local (serials, calibration, MACs).

How: `fastboot erase userdata`, boot the MIUI already on the phone (no flash_all: it rewrites modem/persist and
risks anti-rollback), set-up wizard (user; old phone, passwords known), Magisk-patched boot of the same build
(`fastboot boot`, nothing flashed), adb root shell. A capture script (`tools/android-capture/system-capture.sh`; GPU/UBWC part `capture.sh`)
puts everything into one folder for `adb pull`. For the CCI / camera sequences a kernel of our own (Xiaomi
lavender source, MiCode) with logging, booted with `fastboot boot`.

## 0. Insurance
- `dd` of every partition except userdata (modem/NON-HLOS, dsp, bluetooth, vendor, system, boot, dtbo, abl,
  xbl, tz, rpm, hyp, devcfg, persist, modemst1/2, fsg, ...) - read only, kept on the PC.

## 1. GPU (open: rare CP hangs at the UCHE invalidate; 647 MHz)
- CX / MX voltage (PM660L S3 / S5 via spmi debugfs) once a second under load at each KGSL level.
- GPU registers while rendering: RBBM, CP, UCHE (incl. UCHE_DBG_ECO_CNTL_2), VBIF, TPL1_MODE_CNTL, RB_MODE_CNTL,
  HWCG table, SMMU (CB0 TCR/MAIR/TTBR, SMR/S2CR), GPU PLLs, gfx3d RCG, GX/CX GDSC, BHS/LDO (0x506e000),
  gfx mem-acc (0x01fcf004).
- /sys/class/kgsl/kgsl-3d0 (levels, devfreq), bus votes per level; the blob's TPL1/RB_MODE_CNTL values.

## 2. Display (open: native resolution, smoothness)
- MDSS / DSI / DSI PHY registers, QSEED scaler, TE / vsync set-up; panel init sequence (DT + driver log).

## 3. CPU (S2 Silver cores, S3)
- cpufreq tables and real voltages of Gold and Silver (PM660 S1-S3), OSM / CPR state; scheduler placement.
- Thermal zones and thermal-engine trip points.

## 4. Power and charging (idle goal 1-2 %)
- PM660 charger peripherals (input current limit ~500 mA seen), battery profile, RPM sleep stats, idle current.

## 5. Audio, sensors, IR, vibrator
- mixer_paths in use and codec registers while playing; sensor registry (ADSP / SSC); IR blaster; vibrator.

## 6. Camera (final stage of the port)
- vendor camera libraries and ISP tuning (in the vendor dump).
- With the camera running: clk_summary, regulator_summary, GPIO / pinctrl (power sequence, MCLK), CSIPHY /
  CSID / VFE registers.
- Sensor init sequences over CCI (I2C): logged by our own Android kernel.

## 7. Whole-system picture
- /sys/kernel/debug/clk/clk_summary, regulator_summary, gpio + pinctrl, live device tree (/proc/device-tree),
  /proc/iomem, /proc/interrupts, full dmesg, all PMIC peripherals (spmi debugfs).

## 8. UBWC as the blob does it (user 2026-11-29: "this is well done in Android - study it"; plan kept)
Mesa's a5xx driver has no UBWC (25.0.7 and main: `ubwc_ok = is_a6xx`, flag buffers written 0); the A512 has
UBWC 1.0 and the vendor stack uses it (`vendor.gralloc.enable_fb_ubwc=1`, highest bank bit 14). To write it:
- Command-stream capture of the blob with Mesa's kgsl wrapper (`libwrap`, LD_PRELOAD, writes .rd files) on a
  small native GLES test (build in WSL with the NDK, prepared before the session): render to an offscreen RGBA8
  texture (clear + blend + a few quads), sample it in a second pass (blur-like), swap; and the same through
  SurfaceFlinger (fb UBWC). Decode on the PC with Mesa's cffdump: RB_MRT_BUF_INFO / FLAG_BUFFER, RB_RENDER_CNTL
  FLAG_MRTS, RB_BLIT_FLAG_DST, RESOLVE_CNTL_3, TEX_CONST_3 FLAG / TILE_ALL, flag-buffer offsets and pitches,
  tile mode, sysmem vs GMEM, CCU flushes around the passes.
- Registers under the blob: TPL1_MODE_CNTL, RB_MODE_CNTL, UCHE_DBG_ECO_CNTL_2 (bank bit), RB_DBG_ECO_CNTL.
- Also: whether the blob renders such passes in GMEM or sysmem (our path is sysmem).
First, on iOS (before the session): measure what share of a home-screen frame's bytes goes to CoreAnimation's
offscreen render targets (the part UBWC can cover without touching the display path).

## Session 1 results (2026-11-29, MIUI V12.5.1.0.QFGEUXM, Android 10, Magisk via `fastboot boot`)
Raw data stays local (RedmiNote7\dump\android-session: cap/, report*.tar.gz, bench-sampler*.csv). Not taken:
section 0 (partition dumps, refused by the session's safety check) and logcat; /dev/mem is absent on MIUI
(no raw register reads; debugfs/sysfs only); section 9 (SMMU / TLMM-wide gpio) reset the phone - everything
before it was on disk.
- Android runs 4 KiB pages on all eight cores (`getconf PAGESIZE` 4096).
- **UBWC (section 8): the blob uses it on A512.** ubwctest under libwrap -> .rd captures decoded with cffdump
  (gpu_id 512): RB_RENDER_CNTL FLAG_MRTS/FLAG_MRTS2, RB_MRT_FLAG_BUFFER[0] ADDR / PITCH 64 / ARRAY_PITCH 266240
  for a 256x256 RGBA8 target (full, quarter, depth and small variants captured). Decoding the layout next.
- GPU under load (ubwctest full size; 3DMark Sling Shot / Wild Life): KGSL levels used 160 / 266 / 370 / 465 /
  647 MHz (no 588); CPR gfx voltage 585 / 645-725 / 725 / 790 / **870-925 mV at 647 MHz** (925 = open loop; ours
  runs 647 at CX 848 mV). Silver mostly 1843.2 MHz under load, Gold up to 2208 MHz.
- 3DMark on stock: Sling Shot 2017 (graphics 1927: GT1 13.69 fps, GT2 6.03 fps; physics 2413), Wild Life 375
  (2.25 fps). GFXBench 5.1 needs its server (unreachable): not run.
- Camera (section 6) captured with rear and front preview running.
- iOS restored the same evening: `fastboot flash userdata images/ios16-root.simg` (330 s), then one install boot
  (run rs1): iOS up, home 23.8 / settings 54.1 fps; system language back to English (fresh root). The Messages
  "!" badge is there on the fresh root too: it is made at run time, not stale state.
- Second session (planned for the camera stage, with our own Android kernel via `fastboot boot`): KGSL
  `kgsl_regwrite` trace at GPU start (bank bit / UBWC registers), KGSL snapshot, per-pin GPIO (not the TLMM-wide
  debugfs that reset the phone), raw registers with /dev/mem, CCI sensor init logging.

## Session 2 results (2026-12-18, camera ISP, MIUI V12.5.1.0.QFGEUXM booted with our own rebuild of the vendor kernel)
Raw data and decoded tables stay local (RedmiNote7\dump\akern: cap/, analysis/); the vendor kernel was a capture
tool only, nothing of it is in this repo. The kernel's camera register accessors logged every write/read into a
memory ring (about 50k accesses a second while streaming); 41 scenarios (photo, burst, HDR, night, 48M, portrait,
flash, torch, video 720p/1080p30/1080p60, Slo-mo, time-lapse, front camera, Pro mode ISO/shutter/white-balance
sweeps, open/close) with 1 s samples of CPU/GPU clocks, camera clocks, temperatures and battery current.
What it tells the port's own ISP work (mechanisms only):
- Sensors: rear Samsung S5KGM1 (4000x3000, 4 lanes, plus a phase-detect stream on a second virtual channel), front
  OmniVision OV13855; exposure, frame length and gains are written to the sensor every frame inside a group hold:
  the ISP itself carries no exposure or ISO setting.
- VFE: both cameras on one VFE; most of its per-frame traffic is table uploads (lens shading mesh and local tone
  mapping every frame, gamma/linearization on change) through a banked table port, double-buffered with a bank bit in
  each module; white balance as 8-bit gains with a copy as ratios in the bad-pixel block; three scaler outputs.
- CPP: a 16 KiB microcontroller firmware loaded through the command FIFO, then one command packet per frame
  (stripes of the image, scaler, noise reduction, sharpening); only buffer addresses change from frame to frame; the
  noise settings follow the mode / long exposure, not the ISO.
- JPEG: the hardware uses the standard Huffman tables; quantisation tables are uploaded per encode (standard tables
  at fixed qualities); a 12 MP encode takes about 27 ms.
- Not in the capture: the sensor mode tables for video / 60 fps / Slo-mo (the mode was switched before the capture
  window opened).
- iOS restored afterwards from images/ios16-root.simg. The fresh root still had the first project's
  StartRecorderServer=false, so mediaserverd never served the flashlight and SpringBoard waited for it with the display
  off after the logo; xnu 1509 now removes that key by default (see LEFTOVERS). Also boot once with lv_mgreset=1
  after a restore (the MobileGestalt cache of the image is older than the device tree).
