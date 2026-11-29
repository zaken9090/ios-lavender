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
