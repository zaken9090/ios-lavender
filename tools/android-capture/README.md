# android-capture: Adreno 512 blob UBWC capture kit

A one-time capture on rooted stock MIUI (Android 10, SDM660, KGSL, vendor GLES blob).
It records the blob's command stream (`.rd`) and decodes it on the PC with Mesa
`cffdump`, so we can see how the blob sets up UBWC (flag buffers) on a5xx.

| path | what |
|---|---|
| `bin/libwrap.so` | LD_PRELOAD KGSL ioctl wrapper, arm64-v8a, API 29 (NDK r27c) |
| `bin/ubwctest` | headless GLES 3 test, arm64 PIE, links only system libEGL/libGLESv3/liblog |
| `capture.sh` | runs on the phone as root: info dump, test runs under libwrap, optional surfaceflinger run, then a tarball |
| `decode.sh` | PC/WSL: cffdump each `.rd` to full text, a UBWC digest and per-draw register queries |
| `build.sh` | WSL: rebuilds everything (NDK, libwrap, test, Mesa 25.0.7 decode tools) |
| `libwrap/` | patched libwrap sources (as built) + `patch-libwrap.py` (the patch, documented in the file header) |
| `gles-test/ubwctest.c` | test source |
| `selftest/` | PC-only end-to-end test: libwrap (FAKE KGSL, host glibc) + simulated blob → `.rd` → cffdump |
| `system-capture.sh` | runs on the phone as root: the whole one-time system capture (docs/ANDROID-CAPTURE.md 0-8), see the last section |
| `bin/peek`, `peek/peek.c` | static arm64 read-only `/dev/mem` register reader used by `system-capture.sh` |

## Where libwrap comes from

Mesa has **no** libwrap. This is true for 25.0.7 and also for main as of 2026-11-29: `src/freedreno/decode/` holds only the
readers (cffdump, crashdec, rddecompiler, replay). The KGSL wrapper is the old one in
github.com/freedreno/freedreno `wrap/` (commit `aa1e03a4`, 2020-05-05). It already handles the
ioctls the a5xx blob uses on msm-4.4 KGSL: GPUOBJ_ALLOC/INFO/FREE, GPUMEM_ALLOC_ID and GPU_COMMAND, as well as the older
ISSUEIBCMDS and SUBMIT_COMMANDS. The `.rd` section format is the same one Mesa 25 reads, and cffdump
recognises `gpu_id: 512`. `patch-libwrap.py` fixes several bugs and adds some controls:
- Upstream `ioctl()` returned the fd number **without doing the ioctl** for any non-kgsl fd (binder, ion), so it could never have worked in an Android 10 process. This is fixed.
- A real recursive lock replaces the missing one.
- A NULL dereference on GPUOBJ_INFO for imported dma-bufs is fixed.
- Two out-of-bounds bugs and an `assert()` abort on high fd numbers are fixed.
- Added: `WRAP_LOG`, `WRAP_QUIET`, `WRAP_BUF_LEN_CUTOFF`, `WRAP_GATE_FILE`, `WRAP_MAX_SUBMITS`, and `dlsym(RTLD_NEXT)`.

## Phone side (one session)

```sh
adb push bin/libwrap.so bin/ubwctest capture.sh /data/local/tmp/capkit/
adb shell su -c sh /data/local/tmp/capkit/capture.sh          # info + 4 test captures (~1 min)
adb shell su -c sh /data/local/tmp/capkit/capture.sh --sf     # same + surfaceflinger capture (UI restarts!)
adb pull /data/local/tmp/cap.tar.gz
```
Output is in `/data/local/tmp/cap/`:
- `capture.log`: a summary. Each run line shows `rd=<bytes>`. A warning appears if the rd is tiny, which means the wrapper did not interpose the blob.
- `ubwc_full-0001.rd`: 1080x2340 offscreen, 10 frames.
- `ubwc_quarter-0001.rd`: 270x585 offscreen (`-d 4`), upscaled into a 1080x2340 pbuffer.
- `ubwc_full_zs-0001.rd`: same as full plus a D24S8 renderbuffer, which shows depth flag buffers (`RB_DEPTH_FLAG_BUFFER_*`).
- `ubwc_small-0001.rd`: 256x256. Every buffer is dumped, including flag-buffer contents.
- `*.wraplog`: every KGSL ioctl with hexdumps. GETPROPERTY `KGSL_PROP_UBWC_MODE` (0x1b) and `KGSL_PROP_HIGHEST_BANK_BIT` (0x17) are answered here, along with the GPUOBJ_ALLOC flags/memtypes.
- `*.stdout`: GL_RENDERER, GL_VERSION (driver build), QCOM extensions, frame times, readback pixels.
- `sf-0001.rd` (with `--sf`): surfaceflinger composing with HW overlays disabled (`service call SurfaceFlinger 1008 i32 1`), so it samples gralloc (possibly UBWC) app buffers.
- `info/`: filtered getprop (`getprop-ubwc-gralloc-adreno-egl.txt` is the exact `grep -i -E 'ubwc|gralloc|adreno|egl'`), `/sys/class/kgsl/kgsl-3d0` values, the device-tree kgsl/mdss nodes and every `*ubwc*`/`*bank-bit*` property, GPU dmesg, `dumpsys SurfaceFlinger`, and GPU-tag logcat.

Knobs (env before `sh capture.sh`): `CUTOFF` (bytes, default 4194304), `SF_SECONDS` (6),
`SF_MAX_SUBMITS` (400), `SF_PERMISSIVE` (1 = `setenforce 0` only while the wrapped SF runs, then restored).

### libwrap by hand

```sh
cd /data/local/tmp/cap
TESTNAME=/data/local/tmp/cap/mytest TESTNUM=1 WRAP_LOG=/data/local/tmp/cap/mytest.log \
WRAP_BUF_LEN_CUTOFF=4194304 LD_PRELOAD=/data/local/tmp/cap/libwrap.so ./ubwctest -d 1 -n 10
# -> /data/local/tmp/cap/mytest-0001.rd
```
| env | meaning |
|---|---|
| `TESTNAME`, `TESTNUM` | output is `${TESTNAME}-%04u.rd` (use an absolute path; it is relative to cwd otherwise). Without `TESTNUM` the output is `/sdcard/trace.rd` |
| `WRAP_LOG=file` | verbose ioctl log goes to this file (append). Default is stdout |
| `WRAP_QUIET=1` | no verbose log |
| `WRAP_BUF_LEN_CUTOFF=n` | skip contents of buffers larger than n bytes (render targets, textures). The IB's own buffer is always dumped. 0 or unset dumps all, which is about 10 MB per 1080x2340 RGBA8 surface per submit |
| `WRAP_GATE_FILE=path` | dump submits only while `path` exists (long-running processes) |
| `WRAP_MAX_SUBMITS=n` | stop dumping after n submits |
| `WRAP_SAFE=1` | fsync after every section, sleep around ISSUEIBCMDS (for hangs) |
| `WRAP_GPU_ID`, `WRAP_GMEM_SIZE` | emulate a different GPU (submits are **not** sent to HW). Do not set these for this capture |

`ubwctest` options: `-w -h` surface size, `-d` divisor for the offscreen passes, `-n` frames,
`-q` quads per kind, `-f 0|1` glFlush after each pass (default 1, one submit per pass),
`-z 1` D24S8 on FBO A, `-r 0|1` readback. With libwrap loaded it writes `RD_CMD` markers
(`cmd: f3 pass2 fboB 1080x2340 blur9 sampling texA`) into the `.rd` before each pass.

**surfaceflinger.** `setprop wrap.<name>` only works for zygote-spawned app processes, and only when they
are debuggable or `ro.debuggable=1`. It cannot reach surfaceflinger. `capture.sh --sf` does the following instead:
1. Runs `stop` (netd, surfaceflinger, audioserver, zygote).
2. Starts `/system/bin/surfaceflinger` itself with `LD_PRELOAD` and the gate env.
3. Runs `start netd/audioserver/zygote` and waits for `sys.boot_completed`.
4. Disables HW overlays, opens the gate for `SF_SECONDS`, and drives two swipes.
5. Kills the wrapped SF and runs `stop; start` to restore the normal stack.

Reboot afterwards.

## PC side (WSL)

```sh
bash build.sh            # NDK + libwrap + test + Mesa tools (already built in /root/lv-work/capture)
bash selftest/selftest.sh   # expect SELFTEST_OK
mkdir -p /root/lv-work/capture/run1 && tar -xzf cap.tar.gz -C /root/lv-work/capture/run1
bash decode.sh /root/lv-work/capture/run1/cap      # -> X.txt, X.ubwc.txt, X.query.txt per .rd
```
The tools are in `/root/lv-work/capture/mesa-build/src/freedreno/decode/`. The register database
is compiled in from the Mesa 25.0.7 tree, so no env is needed. The gpu id is taken from the `.rd`
(`gpu_id: 512`), and a5xx register names are applied automatically.
```sh
CFF=/root/lv-work/capture/mesa-build/src/freedreno/decode/cffdump
$CFF --no-pager --no-color ubwc_full-0001.rd > ubwc_full.txt          # full decode
$CFF --no-pager --no-color -s ubwc_full-0001.rd                        # register values per draw only
$CFF --no-pager --no-color --query-delta -q RB_RENDER_CNTL -q 'RB_MRT[0].BUF_INFO' \
     -q 'RB_MRT_FLAG_BUFFER[0].ADDR_LO' -q 'RB_MRT_FLAG_BUFFER[0].PITCH' -q RB_BLIT_FLAG_DST_LO \
     -q RB_RESOLVE_CNTL_3 ubwc_full-0001.rd                             # per-draw, when changed
grep -E 'RB_MRT_FLAG_BUFFER|RB_RENDER_CNTL|RB_BLIT_FLAG_DST|RB_RESOLVE_CNTL_3|RB_MRT\[[0-7]\]\.BUF_INFO|TPL1_MODE_CNTL|RB_MODE_CNTL|RB_DEPTH_FLAG_BUFFER' ubwc_full.txt | sort | uniq -c
grep -B3 -A13 'STATE_BLOCK = SB4_FS_TEX' ubwc_full.txt | grep -A15 ST4_CONSTANTS   # TEX_CONST
grep '^cmd:' ubwc_full.txt                                              # pass markers
```
Notes for reading the output:
- **TEX_CONST.** cffdump does not print the word "TEX_CONST". Texture descriptors appear after
  `CP_LOAD_STATE4 ... STATE_BLOCK = SB4_xS_TEX` + `STATE_TYPE = ST4_CONSTANTS`, as 12 dwords per unit
  in the `A5XX_TEX_CONST` domain. Dword 3 has `TILE_ALL | FLAG`. Dwords 6-11 are unnamed in Mesa's
  a5xx.xml (`{ 7 = 0x... }`), and the flag-buffer address/pitch for sampling should be among them. `decode.sh` extracts these blocks.
- **`RB_MODE_CNTL`, `TPL1_MODE_CNTL`, `UCHE_MODE_CNTL`, `RB_DBG_ECO_CNTL`** are programmed by the kernel
  (KGSL `a5xx_start`, from `qcom,highest-bank-bit`), not by the blob. They are not expected in the `.rd`.
  Their inputs are in `info/devicetree.txt` and in the GETPROPERTY HIGHEST_BANK_BIT/UBWC_MODE replies in `*.wraplog`.
- `RB_RESOLVE_CNTL_3` values documented in a5xx.xml: 0x0 mem->gmem, 0xf gmem->mem with flag,
  0x4 without flag, 0x7 bypass flag result.
- **`rddecompiler`** is a6xx+ only. It fails with `unsupported gpu: 512`, so do not use it here.
- **`crashdec`** reads msm-DRM devcoredumps, not KGSL snapshots, so it does not help on the Android side.

## Verified on the PC / not verified

- **Verified on the PC:**
  - The NDK builds (ELF aarch64, "for Android 29"). NEEDED is only system libs (`libEGL`, `libGLESv3`, `liblog`, `libdl`, `libm`, `libc`).
  - cffdump, crashdec and rddecompiler run.
  - `selftest.sh`: the patched libwrap logic produces an `.rd` that Mesa 25.0.7 cffdump decodes as gpu 512. The decode includes a5xx register names, the TEX_CONST FLAG bit, cutoff/gate behaviour, the import-NULL path, and pass-through of non-kgsl ioctls.
- **Not verified (no phone):** that the vendor blob's calls reach libwrap through the Android 10 linker namespaces, and the surfaceflinger restart sequence on MIUI.

## System capture: `system-capture.sh` (docs/ANDROID-CAPTURE.md sections 0-8)

This is a single read-only run that collects everything the Android session is for, so MIUI only has to be installed once. Build `bin/peek` first with `bash build.sh ndk`.

```sh
adb push bin/peek bin/libwrap.so bin/ubwctest capture.sh system-capture.sh /data/local/tmp/capkit/
adb shell -t su -c sh /data/local/tmp/capkit/system-capture.sh       # -t: the camera step asks for Enter
adb pull /data/local/tmp/sys/report.tar.gz                           # everything except the partition images
adb pull /data/local/tmp/sys/part-img part-img                       # partition images: DEVICE SECRETS
adb pull /data/local/tmp/cap.tar.gz                                  # section 8 = capture.sh
```
The run prints these pull commands at the end.
- **Subset of sections:** `adb shell -t su -c "SECTIONS='1 3' sh ..."`. A re-run replaces only those section folders.
- **Phone reset during section 9:** boot Android again, run `su -c sh .../system-capture.sh --pack`, then pull.
- **No tty:** the camera prompt can also be answered from the PC with `adb shell touch /data/local/tmp/sys/CAM_READY`.

**`part-img/` holds IMEI, serials, MACs, calibration and keys** (modemst1/2, fsg, fsc, persist, ...).
- Keep it in `/data/local/tmp/sys` and on the PC only. Never commit or share it.
- Never flash modemst/fsg/fsc/persist from it.
- It is not part of `report.tar.gz`. `part-img/README-SECRETS.txt` says the same.

The safety rules are listed in the script header:
- `dd` writes only to files under `part-img/`, and `safe_dd` enforces this.
- userdata is never dumped. The other partitions are dumped smallest first, each one only if it fits in the free space minus `PART_RESERVE_MB`. Anything skipped is listed in `0-partitions/skipped.txt`.
- The only sysfs/debugfs writes are:
  - read windows: spmi `address`/`count`, mdss `*_off`, cpr3 `corner/index`, fg `sram`;
  - KGSL `force_*_on`, set only for the seconds of GPU register reads (an unpowered GPU hangs the SoC). These are restored afterwards, also after Ctrl-C.
- Raw registers are read only through `peek`: `/dev/mem` opened `O_RDONLY`, `PROT_READ`, single `ldr w`. If `/dev/mem` is missing or refused, the register reads are skipped (`meta/devmem-test.txt`).
- GPU, SMMU and camera blocks are read only while `clk_summary` shows their clocks on. Display blocks are read only while the screen is awake.
- Each section runs as its own process, with a time limit and its own folder. Errors go to `report/run.log`.

| `report/` | content |
|---|---|
| `meta/` | dmesg at start (before the SPMI probe), getprop, cmdline, kernel config, `/dev/mem` test |
| `0-partitions/` | partition plan, done/skipped lists, SHA256SUMS, dd log (the images and GPT copies are in `part-img/`) |
| `1-gpu/` | KGSL sysfs/devfreq idle and under the `ubwctest` load, GPU DT (pwrlevels, bus votes), msm-bus votes, clk/regulator summaries. `gpu-sampler.csv`: once a second gpuclk, busy, bus, temp, PMIC rails. `gpu-regs-load-*.txt`: GCC GPU branches, gfx mem-acc, GPUCC PLLs/RCG/GDSCs, BHS/LDO, drm/msm `a5xx_registers[]`, UCHE_DBG_ECO_CNTL_2, HLSQ/SP/TPL1 mode, VBIF |
| `2-display/` | fb0 sysfs, SurfaceFlinger/display dumpsys, mdss/DSI/PLL/panel DT (timings, on-commands), mdss debugfs. Registers: MDP `qcom,regs-dump-mdp` ranges, VBIF, DSI0 ctrl/phy |
| `3-cpu/` | cpufreq, cpuidle, module params, OSM/cpr3 debugfs, `cpr3-corners.txt`, thermal zones/trips/cooling, thermal-engine and perf configs, sched/cpuset/stune. `cpu-regs.txt`: fuses, APM, mem-acc, PLLs, SAW, TSENS, OSM, CPRh. `cpu-rails.csv`: PM660 S1-S3, CX/MX vs. clock, idle/load/cool |
| `4-power/` | power_supply, battery/charger DT, RPM/LPM/suspend stats, wakeup sources, fg SRAM, PM660 charger/FG registers, `idle-current.csv` (screen on, then off; USB connected) |
| `5-audio-sensors/` | mixer_paths/platform_info copies, /proc/asound, tinymix (if present), asoc debugfs, sensorservice, sensor configs, vibrator/IR sysfs + DT |
| `6-camera/` | camera file list (paths only), camera DT (power sequence, GPIOs, MCLK), clk/regulator/pinmux idle/rear/front, CSIPHY/CSID/VFE/ISPIF registers (only blocks clocked on) |
| `7-system/` | clk_summary/clk_dump, regulator_summary, pinctrl, `devicetree.tar`, `fdt.dtb`, /proc (iomem, interrupts, ...), modules, getprop, HALs, every SPMI peripheral (`pmic-index.txt`, `pmic-all.txt`), dmesg, logcat |
| `8-ubwc/` | `capture.sh` output and log (its tarball: `/data/local/tmp/cap.tar.gz`) |
| `9-late/` | the riskier reads, done last: GPU SMMU (SMR/S2CR/CBAR 0-2, CB0) and the TLMM-wide `gpio` / `pinconf-pins` |

In the CSV rail columns each value is the two set-point bytes (0x40, 0x41) as read, low byte first. Example: `5003` = 0x0350 = 848 mV.

The user is needed only in section 6. It opens the camera app and waits for Enter (or `CAM_READY`) twice: once for the rear preview, once for the front camera. Section 4 turns the screen off for `IDLE_OFF_S` seconds.

Knobs, set in the environment before `sh`:

| Knob | Default | Effect |
|---|---|---|
| `SECTIONS` | all | which sections run |
| `PART_RESERVE_MB` | 1024 | free space kept when dumping partitions |
| `PART_SKIP` | none | partition names to leave out |
| `GPU_LOAD_S` | 40 | length of the GPU load |
| `PEEK_ANY`, `PEEK_GPU`, `PEEK_SMMU`, `GPIO_DEBUGFS` | 1 | set to 0 to skip that read group |
| `CPU_LOAD_S` | 15 | length of the CPU load |
| `IDLE_ON_S` | 15 | idle-current sampling with the screen on |
| `IDLE_OFF_S` | 30 | idle-current sampling with the screen off |
| `SPMI_SCAN` | 1 | scan every SPMI peripheral |
| `AUDIO_REGS` | 0 | set to 1 to prompt for playback, then read the codec registers |
| `CAMERA`, `CAM_LAUNCH`, `CAM_FRONT` | 1 | camera part, opening the camera app, front-camera step |
| `CAM_WAIT` | 300 | seconds to wait at the camera prompt |
| `CAP_SF` | 0 | set to 1 to run `capture.sh --sf` |
| `LOGCAT` | 1 | include logcat |

**Expected run:**
- About 20-30 minutes. Section 0 takes about 5-10 of them (dd and sha256 over about 6-8 GB of eMMC), and the camera step takes 2-5 minutes of the user's time.
- `part-img/` is about 6-8 GB (every partition except userdata).
- `report.tar.gz` is about 5-30 MB.

**Verified on the PC (WSL), with no phone:**
- `peek`: the static arm64 build. A host build was checked against a file: list syntax, range caps, and "FAULT" followed by the next range after a SIGBUS.
- The script: passes `mksh -n`, `dash -n` and shellcheck.
- Section 0: run against loop devices. The images were byte-identical, userdata and non-block entries were skipped, and the free-space reserve was honoured.
- Sections 1-7 and 9: run as an unprivileged user against fake debugfs, KGSL and DT trees (`SYSCAP_DBG`, `SYSCAP_KGSL`, `SYSCAP_DT`, `PEEK_DEV`). This covered:
  - the force-flag restore and the clock gate;
  - the mdss windows;
  - the cpr3 corners;
  - the SPMI scan;
  - the camera flag;
  - TERM cleanup.

**Not verified (needs the phone):**
- Whether `/dev/mem` exists on MIUI's kernel (`CONFIG_DEVMEM`). If it does not, only the debugfs and sysfs views remain.
- The exact debugfs names: `spmi/spmi-0/{address,count,data}` and its data format, `mdp/*_off|*_reg`, `fg/sram`, `cpr3-regulator/.../corner/index`, `osm/`, `msm_gfx_ldo`, `msm-bus-dbg`. Each one is looked up, and anything missing is logged.
- The KGSL `force_*` names, the `clk_summary` clock names (`gfx3d`, `gcc_gpu_cfg_ahb_clk`, `camss_*`) and the camera DT node names.
- Whether the hypervisor serves EL0 `/dev/mem` reads of the GPU SMMU global space. These reads run last; `PEEK_SMMU=0` turns them off.
- Whether `cat debug/gpio` / `pinconf-pins` is safe on this TLMM (protected pads fault on some msm-4.4 devices). These reads also run last; `GPIO_DEBUGFS=0` turns them off.
- Whether `read -t` receives Enter through `adb shell -t su -c`. The `CAM_READY` flag file always works.
