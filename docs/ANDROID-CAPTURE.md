# One Android session: what to capture (so Android is installed only once)

The user allows wiping the iOS install (userdata) to boot the phone's MIUI with root, measure, and put iOS back
(2026-11-29). iOS comes back with `tools/wsl/mkroot.sh` (IPSW in downloads/ipsw) + `fastboot flash userdata`.
Never write modemst1/2, fsg, fsc, persist; dumps stay local (serials, calibration, MACs).

How: `fastboot erase userdata`, boot the MIUI already on the phone (no flash_all: it rewrites modem/persist and
risks anti-rollback), set-up wizard (user; old phone, passwords known), Magisk-patched boot of the same build
(`fastboot boot`, nothing flashed), adb root shell. A capture script (`tools/android-capture.sh`, to write)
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
