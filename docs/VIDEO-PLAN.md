# Hardware video decode on lavender (Venus behind AppleD5500)

Status 2026-12-08: survey. Video plays today through the software decoders (H264SW, VCPHEVC; xnu 1303/1305/1308).
At boot the lock-screen wallpaper's HEIC is decoded in software inside mediaserverd while all 8 cores are busy:
CollectionsPoster waits on it and was killed by the check-in timeout in 5 of 9 boots (see the wallpaper notes).
A hardware HEVC/H.264 decoder takes that load off the CPU and makes video playback cheaper.

## How iOS 16.7.16 decodes video on the iPhone X (iPhone10,3, T8015)

- Hardware: Imagination VXD (D5500 core), ADT node `/arm-io/vxd`, kext `com.apple.driver.AppleD5500`.
  `AppleAVD` (A12+) and `AppleAVE2` (encoder) are in the kernelcache too; AVD.videodecoder is not used on T8015.
- User side: `/System/Library/VideoDecoders/H264H8.videodecoder` (dyld shared cache) holds both
  `AppleD5500WrapperH264Decoder*` and `AppleD5500WrapperHEVCDecoder*` (and MPEG-4). VideoToolbox loads it;
  `AppleD5500CheckPlatform()` looks up the IOService class `AppleD5500`. Without that service the plugin says no
  and VideoToolbox falls back to the software decoders, which is what happens now.
- The kext does the codec work: it parses SPS/PPS/VPS and slice headers (`CH264Decoder`, `CHEVCDecoder`,
  `host_dpb`, `rpl`), manages the DPB and bumping, builds VXD command buffers and loads the VXD firmware.
  The user plugin only moves compressed samples and output pixel buffers. That makes the kext ABI the right
  place to put Venus behind: Venus also takes whole NAL units and does parsing, DPB and reordering in firmware.

### AppleD5500 user client (from H264H8.videodecoder, `IOServiceOpen(service, task, 1, &conn)`)

| selector | caller | call | input struct | notes |
|---|---|---|---|---|
| 0 | AppleD5500CreateDecodeDeviceInternal | IOConnectCallStructMethod | 0x110 B, out 0x48 B | creates a decoder context: in +0x00/+0x04 two args (size), +0x08, +0x10 codec byte; out +0x08 context id, +0x1c 16 bytes kept by the plugin |
| 1 | AppleD5500DestroyDecodeDeviceInternal | IOConnectCallStructMethod | 4 B | context id |
| 2 | AppleD5500DecodeFrameInternal | IOConnectCallStructMethod | 0x858 B | one sample: where it sits in the ring, NAL lengths, output surface, timestamps |
| 3 | AppleD5500MapPixelBuffer | IOConnectCallStructMethod | 8 B | (context, IOSurface id) of an output buffer from the pool |
| 4 | AppleD5500UnmapPixelBuffer | IOConnectCallStructMethod | 4 B | |
| 5 | AppleD5500SetCrpytSession | IOConnectCallStructMethod | 0x18 B | FairPlay content only: answer "not supported" |
| 7 | D5500FrameReceiver::AddIODispatcherToRunLoop | IOConnectCallAsyncMethod | - | registers the notification port; decoded frames come back as async messages |

Tools: scratchpad `stubres.py` resolves dyld-cache stub islands (ipsw `dyld disass` runs out of memory),
`sites.py` lists the IOKit call sites with their selector and sizes.

### The ABI in detail (read from H264H8.videodecoder, 2026-12-08)

Service and properties:
- `IOServiceMatching("AppleD5500")`. Without a match the plugin registers nothing.
- With a match it registers 'avc1'. 'hvc1' is registered only if the CFBoolean property `HEVCSupported` is true.
- `allow-oold` (CFData, searched recursively): absent means OOLD mode 2.
- All selectors are IOConnectCallStructMethod except 7, with no scalar arguments.

Bitstream IOSurface, created by the plugin (name "Apple D5500 video decoder bitstream", pixel format 'avc1'/'hvc1'):
- `[0, S)` is the input ring: each sample takes len+0x10 bytes and is copied raw, length-prefixed (AVCC).
- `[S, S+0x10000)` holds 63 response records of 0x410 bytes each.
- S = area×4 for areas below 1080p, otherwise area×2; at least 1 MB.
- Before selector 0 the plugin writes the parameter-set blob at offset 0: all SPS then all PPS (HEVC: VPS/SPS/PPS), each with a big-endian nalLenSize prefix.
- The blob is overwritten later, so the kernel reads it during selector 0.
- Selector 3 maps this surface as index 0x80.

Selector 0, create (input 0x110):

| Off | Size | Field |
|---|---|---|
| 0x00 | 4 | width |
| 0x04 | 4 | height (aligned to 16) |
| 0x08 | 4 | (nalLenSize<<24)\|blobLen |
| 0x0c | 4 | nalLenSize (1, 2 or 4) |
| 0x10 | 1 | codec: 2 = H.264, 3 = HEVC |
| 0x11 | 1 | power mode |
| 0x14 | 4 | OOLD |
| 0x18 | 4 | skip-to-IDR off |
| 0x1c | 4 | scaling on |
| 0xa0 | 4 | bitstream surface ID |
| 0xa8 | 0x68 | scaler coefficients |

Selector 0 output (0x48):
- +0x00: DPB size. The pool gets min(v,17)+3 buffers for H.264, v+3 for HEVC.
- +0x08: device type.
- +0x10: info block.
  - +0x00, +0x04: coded width and height in 16-pixel units. They become the pixel buffers' ExtendedPixelsRight/Bottom, so the kernel chooses the padding, e.g. to Venus's 128/32 alignment.
  - +0x1c: full range.
  - +0x20: chroma_format_idc.
  - +0x24, +0x28: luma and chroma bit depth minus 8.

Selector 2, decode (input 0x858):

| Off | Field |
|---|---|
| 0x00 | len |
| 0x04 | frame# (counts from 0) |
| 0x08 | output pool index |
| 0x0c | second index or ~0 |
| 0x10 | ring offset |
| 0x14 | S |
| 0x18 | fps |
| 0x2c | mode |
| 0x30.. | crypt fields |

- The plugin reads only +0x88 (error) and +0x8c of the 0x410 output.
- No drop, EOS or flush ever reaches the kernel.

Selectors 1, 3, 4, 5:
- Selector 3: `{u32 index, u32 IOSurfaceID}`. Pool indexes are 0..N-1; 0x80 is the bitstream surface.
- Selector 4: `{u32 index}`.
- Selector 1, destroy: the input is garbage. The output is 0x84 bytes: +0x02 u16 count, +0x04 u16 indexes to release.
- Selector 5, crypt: answer "not supported".

Selector 7, async registration:
- Input is 16 bytes `{u64 callback, u64 refcon}`, with a zero async reference array. The kernel puts the callback in asyncRef[1] and the refcon in asyncRef[2].
- Every frame completes with `sendAsyncResult64(ref, 0, {frame#, status, slot}, 3)`.
  - Status 0 is OK. Any other status emits the frame without a picture.
  - Frames come in decode order; up to 4 can arrive out of order.
- The plugin then reads record `S + slot*0x410`:

| Rec off | Field |
|---|---|
| +0x06 | u16 count of buffers that left the DPB |
| +0x08 | u16 their indexes (they are released) |
| +0x88 | error |
| +0x94 | pool index of the decoded picture (the one submitted with this frame) |
| +0x9c | ring offset consumed |
| +0xa0 | its length (freed from the ring) |
| +0xa8.. | metadata, zero is fine |

- Pool buffers carry 2 references: one is dropped when the frame is emitted, the other when its index appears in a release list.
- VideoToolbox does the display reordering, so Venus runs with OUTPUT_ORDER = decode.

Output formats and pixel buffers:
- Formats: '420v'/'420f' for 8-bit 4:2:0; 'p420'/'x420' etc. for 10-bit.
- Pixel buffers use a row alignment of 64 and a plane alignment of 4096. The decoder writes straight into the IOSurfaces mapped with selector 3.

Mapping to Venus:
- Convert AVCC to Annex-B: replace each length prefix with a start code. Use a bounce input buffer, since the ring is the plugin's.
- Selector 0: SESSION_INIT, then parse the SPS for the size, DPB and bit depth.
- Selector 2: ETB with frame# as the input tag, and FTB of the given pool buffer.
- FBD and the dynamic-mode RELEASE_BUFFER_REFERENCE events fill the record's release list.
- Output memory has two routes:
  - (a) Venus decodes into contiguous memory below 4 GB, and the kernel copies into the IOSurface.
  - (b) Zero-copy: a translating Venus SMMU context with page tables over the IOSurface pages. This is the end goal; (a) comes first.

## Stage 1 result (xnu 1322, mk_venus1.py, kernel run-48126537067, 2026-12-08)

`lv_venus=5` (default 0): run vn5c - "HFI up: VENUS READY", firmware `VIDEO.VE.4.4-00066` (PROD, built
Nov 28 2019), hw version 0x30330501, SYS_INIT done with error 0 and 83 properties; CODEC_SUPPORTED decoders
0x73fe (H.264 0x2 and HEVC 0x2000 among them). iOS boots normally next to it. What it took:
- The venus GDSC is on at boot; core0 GDSC, the video branches and the vcodec0 handoff as in Linux; the core
  clock root is left as found (XO).
- No Venus register may be read before the firmware runs (vn2 hung on the wrapper/CPU_CS reads).
- PAS 9: init_image, mem_setup (0x98000000 + 0x500000, image relocatable), auth_and_reset, VIDEO_VAR all 0;
  set_remote_state(resume) gives -48, as Linux expects on the first start.
- MMSS SMMU (0x0CD00000): 52 SMRs, 17 CBs, only SMR0 in use, unmatched streams fault. 18 Venus streams
  (0x400..0x42d) on an identity bank (CB16, M=0) work; the plain-ldr/str rule holds here too.
- HFI memory: 0x98800000 hung the phone on the first access (vn5; not reserved in the DT, cause unknown); the
  modem pool works. The UC region must be aligned: 4 KB aligned gave boot status 4 (refused), 1 MB works.
- Polling only; the debug queue gives the firmware's own log lines ("fw:").
Open: the SFR page reads "CPUSS WD Timeout or Unknown Exception" right after a clean init (stale text or
the firmware's default; watch it in stage 2).

## Stage 2 result (xnu 1323, mk_venus2.py, kernel run-48139547549, 2026-12-08)

`lv_venus=6`: run vd5 - "TEST DECODE PASSED": a built-in H.264 stream (4 frames 128x128, baseline) decoded by
Venus, all 4 NV12 frames bit-exact with ffmpeg's decode (CRC32 of the frame and of the Y plane), EOS and the
whole teardown (STOP, RELEASE_RESOURCES, SESSION_END) clean. Run vd6 (`lv_venus_codec`, default 3 = both): the same 4 frames as
HEVC (libx265, VPS+SPS+PPS, IDR, 3 TRAIL) are bit-exact too. NV12 out: stride 128, UV right after 128 lines.
What it took (runs vd1-vd4):
- The decode core's GDSC under software control. With HW_CONTROL (as Linux sets it) the firmware hung at its
  first core job ("VenusCoreCtrl: SID_1 = 0x0", then no EBD, no answer to STOP). Boot-arg `lv_venus_hwctl`,
  default now 0.
- Core clock root GPLL0/4.5 = 133 MHz (`lv_venus_rcg`, default now 0x508; XO alone did not cure the hang but
  the firmware boots 3x faster). Encoding: 1080p takes ~52 ms a frame at 133 MHz, ~23 ms at 300 MHz; xnu 1434
  raises the clock to `lv_venus_rcg_hi` (0x503 = GPLL0/2 = 300 MHz) while the live encode sessions need more than
  `lv_venus_enc_px` (24 Mpx/s), and back after. All 20 Venus streams in the SMMU (`lv_venus_nsid`, default now 20).
- Output buffers in dynamic mode (BUFFER_ALLOC_MODE). Static SET_BUFFERS for OUTPUT is refused ("Invalid 2
  buffer"). FRAME_SIZE is for the input only.
- The firmware raises SESSION_SEQUENCE_CHANGED (0x1000003, data sufficient 0x1000001) on the first IDR and holds
  the frame until SESSION_CONTINUE. Reference outputs come back with flag READONLY (0x200) and are freed by
  RELEASE_BUFFER_REFERENCE events (0x1000006) later.
- Internal buffers for 128x128: SCRATCH_1 160 KB + PERSIST_1 148 KB; 18 outputs required (hold count).
The per-frame times in the log (22-34 ms) are the polling loop (IOSleep(1) per check, firmware debug log on),
not the decoder; real throughput needs the IRQ (SPI 287) and the debug log off.

## Stage 3a result: a translating Venus SMMU bank (xnu 1324, mk_venus3.py, 2026-12-08)

With `lv_venus_iommu=1` the Venus bank (CB16) translates:
- IOVA 0-3 GB is an identity map of 1 GB blocks, so the firmware, the HFI region and the pool buffers keep their addresses.
- IOVA 3-4 GB is a window mapped page by page. The tables live in the modem pool, Normal NC.

The test decode in runs vi7/vi8 (and vi9, the cleaned patch: known-good kernel run-48162630346) wrote its output into ordinary cacheable kernel pages above 4 GB (PA 0x10e928000) through the window. H.264 and HEVC are bit-exact. So iOS's own IOSurface pages can be Venus outputs, with no copy and no contiguous memory.

What it took:
- The bank is programmed the way Linux's arm-smmu does it: SCTLR M|TRE|AFE|CFRE|CFIE, CBAR BPSHCFG non-shareable, TCR SH0 outer shareable, TCR2 SEP upstream, and TTBR0 written in one 64-bit store.
- Without those settings, runs vi2-vi6 faulted on every walk, including the SMMU's own ATS1PR (PAR 0x203). That happened whatever the tables held, wherever they were, and from either start level. Which of the settings matters was not isolated.
- Faults must terminate, never stall (CFCFG 0). In vi1 a stalled Venus access held the MMSS bus, and iOS never reached SpringBoard.

## Stage 3b result: AppleD5500 on Venus (xnu 1325, mk_venus4.py, 2026-12-09)

`lv_venus=7` publishes an IOService `AppleD5500` (user client `AppleD5500UserClient`, property `HEVCSupported`).
H264H8.videodecoder in mediaserverd finds it and VideoToolbox decodes through Venus.

Run va4 (kernel run-48172067156): a YouTube video in Safari, H.264 360x640.
- 1646 frames in, 1646 done, 0 errors, 0 pool index mismatches, none copied (all written in place).
- 5.4 ms per frame from the decode call to the answer. That includes the 1 ms polling of the message queue.
- The user watched it: normal speed, the right colours.

How it works:
- The pool pixel buffers have Venus' own NV12 layout. Selector 0 answers the coded size as stride 128-aligned
  and lines 32-aligned, the plugin turns that into the buffers' extended pixels, and CoreVideo lays the planes
  out the same way as Venus (run va2: Y bytes per row 384, UV plane right after 640 lines; Y starts at 4096).
  The surfaces are mapped into the IOMMU window and Venus writes them in place. A surface with another layout
  gets a private buffer that is copied over (never needed so far).
- The plugin's pool size comes from Venus' output count (18 for 360x640: DPB answer 15).
- One Venus output is queued per decode call, so the picture lands in the buffer the plugin sent with that frame.
- READONLY outputs stay references. Venus' RELEASE_BUFFER_REFERENCE events put them on the next frame's
  release list; the rest are listed in the reply of selector 1.
- A decoded frame moves the IOSurface's seed (`sweet_surface_touch`). GL keeps texture copies by (id, seed):
  without the new seed the recycled pool buffers showed old frames (run va2, "frames changing very fast").
- Cache: the ring sample and the response record are cleaned/invalidated around the kernel's access, the
  output planes before Venus gets them and after it wrote them.
- A pump thread drains the message queue: every 1 ms while a session lives, every 1 s otherwise.
- The IOMMU window has an allocator now (1 MB granules, unmap with a TLB flush).

Refused at selector 0, so VideoToolbox stays on its software decoder:
- Anything that is not 4:2:0 8-bit: H.264 profiles other than 66/77/88/100, HEVC other than Main / Main Still.
- The wallpaper's HEIC tiles are HEVC profile 4 (range extensions): refused, decoded in software as before.

Open:
- One HEVC 512x512 Main session per boot is created and closed by mediaserverd with no frame (a probe or a
  tile session; not looked into).
- Twice (va2, va3) the phone stopped answering USB commands some minutes after a video and a sleep. iOS itself
  kept running. Runs va4 (video, then 150 s of sleep) and va5 (1677 frames, then 600 s of sleep) did not
  show it.
- Screenshots of a playing video tear (lv:shot reads the panel over several frames).
- HEIC wallpaper tiles (HEVC profile 4, not 4:2:0 8-bit) are refused at create and stay with the software
  decoder; every boot opens one HEVC 512x512 session that ends with no frame.

### The Venus interrupt (xnu 1328, mk_venusirq.py, 2026-12-09)

The message pump polled every 1 ms while a session lived. Now SPI 287 (INTID 319, level; the stock vidc node)
wakes it: the handler does what Linux's venus_isr() does (status read, CPU_CS_A2HSOFTINTCLR, WRAPPER_INTR_CLEAR)
and the pump sleeps until it, a waiter, or a safety look (`lv_venus_irq_ms`, 100 ms with a session, 1 s
without). `lv_venus_irq=0` polls as before; an interrupt storm or 20 messages with no interrupt fall back to
the poll by themselves. Run vq1 (kernel run-48186350389, the same YouTube video): 1661 frames, 0 errors,
5128 us per frame (5372 with the poll); 5006 messages, 4983 interrupts, 6824 pump wake-ups in 143 s (the poll
woke about 1000 times a second for the life of the session).

### On by default, 1080p, HEVC (xnu 1329-1331, 2026-12-09)

Test media without sound (the user's rule: no video with sound): a LAN page that plays three own ffmpeg test
files muted and inline - H.264 High 1080p30, HEVC Main 1080p30, H.264 High 720p60 - and reports
`getVideoPlaybackQuality()` every second.

- **Idle cost** (screen off, on battery, 180 s each): 1335 / 1341 mW with lv_venus=0, 1346 / 1363 mW with 7 -
  about 16 mW, at the edge of the noise. The clocks stay on; gating them is not worth a patch now.
- **Robustness** (run vr1): pause and resume of a playing video, mediaserverd killed in the middle of one
  (the session closes: 795 frames, 0 errors; the system goes on, lv:fastboot answers).
- **xnu 1329** (mk_venusdef.py): `lv_venus` is 7 by default; `lv_venus=0` gives the software decoders back.
- **1080p** (run vg2): H.264 1080p30 600 of 600 frames, 0 errors, 0 dropped; H.264 720p60 1200 of 1200.
  The pool is 18 surfaces of 3 MB in place.
- **HEVC** (xnu 1331, mk_venusreconf.py): the 1080p HEVC file gave a black picture whose clock ran. After the
  parameter sets Venus sends SEQUENCE_CHANGED; for this stream with "insufficient resources", and the plain
  SESSION_CONTINUE the driver answered with made the firmware say "vDec_Continue: Load Resources failed due to
  internal buffer attachment". Now, as Linux's vdec does: requirements asked again, output count and size
  stated again, the scratch buffers released and set anew (here 2 released, 25 MB set; the persist ones stay),
  then CONTINUE - all inside the message pump. Run vh1: HEVC 1080p30 twice 600 of 600 frames, 0 errors, the
  H.264 files as before. A new sequence with another picture layout or more outputs than the pool has ends
  the session with errors (not seen yet). `lv_venus_reconf=0`: the old answer.

Known-good kernel: run-48199584793 (xnu 1325-1331).

## Plan

1. **Venus bring-up in the kernel** (xnu patch, boot-arg `lv_venus`, default 0 until it works): GDSCs (venus,
   venus core), clocks, SMMU context for Venus, firmware load through TZ PAS (`image/venus.mdt` + `.b00`-`.b04`,
   ~0.95 MB, in the phone's own `modem` FAT partition: `topaz_part_fw_size/read` (TopazModem.cpp) read them, so
   nothing is packed or copied into the repo), HFI queue table, SYS_INIT,
   SYS_GET_PROPERTY. Log lines `LV VENUS`. Success = SYS_INIT_DONE and the firmware version string.
2. **Test decode in the kernel**: one session, H.264 then HEVC, a small built-in stream (generated, not
   downloaded), output NV12 into a kernel buffer, CRC logged. Measures the decode time per frame.
3. **AppleD5500 emulation**: an IOService named `AppleD5500` with user client type 1 and the selectors above.
   Bitstream from the ring IOSurface goes to Venus as is (length-prefixed NALs to Annex B if Venus needs it);
   Venus output buffers are the IOSurfaces from MapPixelBuffer (mapped into the Venus SMMU context), or a
   Venus-side pool copied into them if the stride/alignment rules do not match (NV12, 128-byte stride,
   32-line plane alignment on Venus 4xx). Frames are sent back through the async port in display order.
4. **Check on the phone**: Photos video, Safari video, the boot wallpaper (CollectionsPoster HEIC decode time
   and kills), CPU load during playback (LVP lines), idle current with the Venus clocks gated.

Rules: tunables are boot-args with defaults; the Venus firmware stays on the phone; no Apple files in the repo.

## Camera: switching cameras and the front photo (xnu 1437-1439, 2026-12-14)

- **1437 (mk_camswitch.py):** the iOS flip from the rear to the front camera started the front path while the
  rear one was up; the old path is now taken down as the old camera (its CSIPHY, CSID and phytimer) first.
- **1438 (mk_camvfepower.py):** every camera session after a path take-down got only VFE bus overflows. Keeping the
  VFE0 power domain on cures it (runs cf1214zn-zq); writing the VFE's SMMU entries again does not. Some VFE state
  that our set-up does not program is lost with the domain (not understood yet, LEFTOVERS). `lv_cam_vfe_off=1`
  powers it off as before.
- **1439 (mk_ispstillreq.py):** a front photo crashed mediaserverd and left the screen dark. The front camera
  flashes with the display, so H10ISP gives the still's buffers on the prepare command and sends the capture
  command after it; the kernel gave the still before the capture command, so H10ISP's pending-still count never
  went back to 0, and stopping the stream posted StillImageCaptureFailure for a still already delivered (the
  coordinator node left its dispatch group twice). Now each capture command (op 0x21c) allows one still; buffers
  that wait `lv_isp_still_wait` ms (1000) without one still get a still, with a log line.
- **1440 (mk_ispflash.py):** the display flash's full-screen layer stayed up after a front photo (screen one flat
  colour, no touches). H10ISP takes it down when the still's metadata says the flash fired (section 0, +0x2a; it
  then posts PreFlashComplete and FlashFired). A capture command after PrepareCommand(1) (op 0x135) - the display
  flash's sequence - now marks its still. `lv_isp_flash=0`: never.
- **1441 (mk_ispflashlook.py):** the layer's colour is the AWB section's RGB estimate (section 4, +0xac..+0xb0,
  1.0 = 0x10000); we wrote the gains there (1.0 = 0x1000), so the flash was dark purple. Now the light's colour (the
  inverse gains, the strongest channel 0xffff), as a True Tone flash. The still waits `lv_isp_flash_wait` ms (150)
  after the capture command so the light is in the picture.
- **Camera on by default (1442 mk_camdefault.py + userland):** `lv_isp=1`, `lv_isp_platform=0xa0` in the kernel;
  LVMetal gives mediaserverd a device by default and `lv_gl_soft` names no program by default. With softpipe GL in
  mediaserverd (OSMESA_SOFTWARE set for the process) LVMetal's GPU path failed, NRF's noise-reduction passes did
  not run and every photo (and its thumbnail) was green.
- **1443 (mk_camawb.py): automatic white balance.** The conversion had two fixed gains (one rear run's grey world)
  for both cameras and every light. Now each frame's mid-tone cells (every 4th row) set them: the near-grey cells
  (red and blue within 25 % of green with the gains in force) when they are at least 2 % of the cells, else grey
  world; R 160..1000/256, B 160..1200/256, 1/8 of the way a frame, one state per camera. Run cf1214zx: rear
  R 371 B 610, front R 390 B 455 (the front's blue cast gone, a monitor's real colour kept). `lv_cam_awb=0` or
  `lv_cam_wb_r`/`lv_cam_wb_b`: fixed gains.
- **1444 (mk_crashimg.py):** CRASH lines name the file (and file offset) of pc, lr and each frame outside the shared
  cache - for a rare mediaserverd SIGSEGV after a rear photo (run cf1214zx, pc outside libOSMesa and LVMetal, not
  seen again in 11 photos of runs cf1214zy/zz).
- **Modes (runs md1214a-h):** Portrait (single-camera, "natural light"), Square, Pano (preview, sweep start/stop)
  take pictures; Slo-mo records (HEVC "240 fps" session, but the sensor gives 30 fps - real slow motion needs the
  S5KGM1's 120 fps mode 5 and a faster conversion); Time-lapse previews and its UI records, but no encoder session
  opens and no movie appears (open; the Camera app's own log is not reachable with applog_name).
  Diagnostic trap: with sweetstderr=mediase VideoToolbox's preview rotation fails (-12219) in time-lapse - an
  artefact of the logging, not a defect.
- **1446 (mk_ispreturn.py): ReturnAllUnusedBuffers.** H10ISP's stopReceive waited 2001 x 1 ms for the buffers
  the kernel still held (StopCamera dropped them). Now command 0x104 sends each queued buffer back ({0, 0, sid})
  and every camera stop is 2.2 s shorter (mode change reconfiguration ~3 s -> 0.6-0.9 s; changes that also
  restart the audio IO still wait ~2 s in the HAL after the Actuator device's IO stop - open).
- **1447 (mk_actslew.py): the lens glides.** Camera start jumped the lens from rest to its code and the park was a
  jump: audible clicks. Both now go in steps of lv_act_slew codes (16) lv_act_slew_us apart (1000). AF moves stay
  single writes (gliding them tore frames and made the contrast AF rescan every 2.5 s).
- **1448 (mk_livewait.py): a camera start waits for the last stop.** With 1446 a mode change can start the camera
  ~85 ms after the stop, while the live thread is still parking the lens and switching the sensor off: the start
  found the camera busy, the ISP ran without frames and mediaserverd reset the session after 2 s (Camera:
  AVFoundation -11819; seen every time on the switch to time-lapse). Now the start waits (20-30 ms seen).
- **Time-lapse: no frames - fixed by 1450.** CAMTimelapseController captures only once focus is locked; the lock
  completes when the frame metadata's ManualFocusCommandID (AF section +0xaa4, echoed from ISP command 0x702)
  reaches the request's ID. iOS's autofocus processor (CMCapture) took the manual focus request but never sent
  0x702: when it is created it reads the stream's supported properties, and H10ISP left the focus commands
  (ManualFocusNow, LockAFNow, ...) out because the channel info (ISP command 0x10d) did not mark a focus actuator
  (bit 0 at +0x30; the property table entries require it). 1450 (mk_afcap.py) sets that bit for the back camera
  (boot-arg lv_cam_afcap=0: off). Run af1214e: focus lock by 0x702, 20 stills in 30 s, the movie saved; photo
  and tap to focus unchanged (af1214f). Found with a DIAG method hook in mediaserverd (removed). 1449
  (mk_rootcamlog.py, DIAG): optional Camera log-level root file (did not raise the stderr copy above error level).
- **Slo-mo at the sensor's real rate (1451-1453, open).** Slo-mo asks H10ISP for 240 frames/s (config 3, command
  0x208). 1451 (mk_camhfr.py) keeps the maximum rate per channel and starts the S5KGM1's 2000x1500 mode 3/4/5
  (60/90/120 frames/s; the sensor really gives 120, 600 frames in 5 s) and runs the frame tick at that rate; the AE
  caps the exposure at the shorter frame. 1452 (mk_ispdual.py) converts each frame once for both outputs (preview
  and video, same size and format), 1453 (mk_ispebands.py) can add conversion bands on the Silver cores
  (lv_cam_ebands, weight lv_cam_ewt). Measured (runs hf1214a-f): frames to iOS 48 -> 75 -> 95 a second, but the
  CPU conversion (~48 ms of CPU a 1080p frame) saturates all cores, the Camera app then missed the record button,
  and the encoder takes 22-29 ms a 1080p HEVC frame at 300 MHz with one input in flight (~28 frames/s reached at
  60). So 1451 is off by default (lv_cam_hfr=1 on, lv_cam_hfr_max) and Slo-mo records 30 real frames a second as
  before. Real slow motion needs the conversion off the CPU and a faster encoder. The GPU was tried (runs
  gp1214a-gp1215h, removed; see LEFTOVERS): a compute shader in mediaserverd converted the raw frames correctly
  and took the kernel's CPU from ~120 % to ~50 % at 30 frames/s, but with the camera's UI on screen a job waits
  10-35 ms in the GPU's single ring behind backboardd's frames (7-12 ms of its own): at most ~30 frames/s through
  the GPU, waited for in the tick or one tick later, against ~95 on the CPU bands. The GPU has no room left next
  to the UI; what is left is the VFE's pixel pipeline (not reverse-engineered) and the encoder. 1454
  (mk_vencnin.py, lv_venc_nin, default 2) gives Venus two input buffers instead of the one it asks for, so the
  next picture is copied while the last is encoded: Slo-mo at a 60 frames/s sensor (lv_cam_hfr=1
  lv_cam_hfr_max=60) now encodes ~41 frames/s instead of ~28 (run vn1215a: 301 frames in ~7 s, 21-26 ms a frame
  in Venus), 30 frames/s video unchanged (all frames). Beyond that the core clock decides: Linux's SDM660 load
  table wants 269 MHz for 1080p30, 355 for 1080p60 and 518 for 1080p120 encoding; 300 MHz is the most at the
  current CX vote.
  1455 (mk_venustop.py) makes Slo-mo at 60 real frames a second the default (lv_cam_hfr=1, lv_cam_hfr_max=60)
  and gives Venus a third clock step for it, 400 MHz (GPLL0 / 1.5, lv_venus_rcg_top) above lv_venus_enc_px2:
  17-18 ms a frame, 352 frames in a 7 s recording (runs vc1215a/b). 600 MHz reset the phone (run vc1215c).
- **Video / Slo-mo preview stood still (fixed, 1456-1459).** A few seconds after switching to Video or Slo-mo the
  viewfinder stopped (two screenshots seconds apart identical to the pixel, no display swaps, the ISP still
  sending frames); at Slo-mo with autofocus the frozen frame was often one from the middle of a focus scan, which
  looked like "Slo-mo is out of focus". Cause: D22's AVCaptureSession.plist sets
  displayPipeRequiresPacked10BitPixelFormatForP3Input, so the Preview Scaler (a 90 degree VTPixelRotationSession)
  turns the 709-tagged video frames into P3 'p420' (10-bit packed). VideoToolbox gives that to the M2S scaler only
  when it advertises IOSurfaceAcceleratorFormatOut2PlanesPacked42010 and, because the colour changes,
  kSurfaceAcceleratorCapabilitiesColorManager; else its software rotator fails every frame with -12219 (it cannot
  convert colour). The earlier p420 tries (1431, 1445) advertised the format only. 1458 (mk_m2sp420.py) advertises
  both and writes p420 / pf20: the rotation into an 8-bit picture from a ring of three in the GPU pool, then the
  709 -> P3 conversion on Y'CbCr and the 10-bit packing in one pass; the p420 surface names the 8-bit picture as
  the one the display shows ("lv-show"), so VIG1 scans it as before. A 1:1 crop at an even offset (Video's
  2304x1296 frames with the 1920x1080 picture inside) is now moved, not filtered (145 ms -> a few ms a frame).
  Result (run p4d): Video preview 30 frames/s, Slo-mo 22-28, P3 + packing 10-12 ms a frame. Found with
  lv_camdiag=2 (LVMetal: each capture node's buffers a second; the Preview Scaler took frames and sent none).
  Autofocus on the way (1456, 1457): the AF looks at 30 frames a second whatever the sensor rate (lv_af settle
  counts stay ~33 ms), and the DW9800 actuator drops a code written while it still moves (status 0x05 bit 0, run
  af1215o: the chip held 16 codes short), so a code is written only when it stands (lv_act_wait). In Photo mode the
  test's second tap on the location alert's «Cancel» lands on the preview: iOS's tap-to-focus there, not a fault.
  1459 (mk_isp709.py, lv_isp_709): the ISP converted every stream with BT.601 while iOS tags the Video / Slo-mo
  '420v' frames BT.709 (Photo's '420f' BT.601); video range is now converted with the 709 matrix. Same scene
  (runs rg1215a/b): Video preview saturation 12.6 -> 12.2 (Photo 12.05), recordings unchanged (0 errors).
- **Photo mode: Live Photo's intermediate JPEGs, the preview at 30 (fixed, 1460, 1461, glplanes).** With Live
  Photo on, BWIrisStagingNode sends every camera frame (up to 30 a second: AVCapturePhotoOutput's Live Photo movie
  frame duration is 1/30) to the intermediate JPEG compressor, a ring of the last ~1.5 s for the Live Photo movie;
  an iPhone does that on its JPEG block. Here one 1504x1128 encode took 45-63 ms of a Gold core, so the whole Photo
  pipeline ran at 15-18 frames a second and the preview with it (runs gp1215e/f, jb1215b, user backtrace of the
  encode requests). Three changes, each needed:
  - xnu 1460 (mk_jpegpar.py, lv_jpeg_par=4, lv_jpeg_swt, lv_jpeg_pri): the encoder codes the frame in strips on
    the caller and 4 Silver worker threads, with a restart interval of one MCU row (baseline JPEG, same tables);
    24 ms a frame, 30 encodes a second.
  - With the pipeline at 30 the Gold cores were full and the preview fell to 3 frames a second. Not CPU alone:
    backboardd copied the preview's two planes (2.5 MB) with glTexImage2D for every frame, 40-90 ms under load
    (glpace "tl: long f ... uploads 2 (2538 KB)"). userland patch_planeshare.py + mesa osmesa-planes.patch
    (glplanes=0 off): the luma (GL_RED_EXT) and chroma (GL_RG_EXT) planes of '420f'/'420v' surfaces are the GPU's
    textures in place (R8 / R8G8 at the plane's offset and rows), as on an iPhone.
  - xnu 1461 (mk_m2sfast.py, lv_m2s_fast): M2S writes a GPU-pool destination through the pool's cacheable view and
    no longer flushes the source's uncached mapping: preview rotation 18 -> 7 ms, inference scaling 16 -> 5 ms.
  Result (runs jp1215q/r, rg1215c): Photo preview 30-31 frames a second with 29-30 JPEGs a second; Live Photo taken;
  Video 188 frames / Slo-mo 305 frames recorded, 0 errors. One screenshot of five was torn in its lower half
  (lv:shot during a frame), the others clean.

- **Camera report of 2026-12-15 (1462-1467).** The user saw: the lens heard at work all the time, a long black
  screen at each mode switch, flashlight levels that did nothing, recorded movies full of artifacts, the front
  camera upside down. 1462 (mk_aflocal.py, lv_af_local) refocuses from the locked lens position in a short climb
  (8 positions / 0.8 s instead of a 23-position sweep). 1463 (mk_frontrot.py, lv_cam_front_rot) turns the front
  camera's rows by 180 degrees. 1464 (mk_camlinger.py, lv_cam_linger_ms=4000) leaves the sensor in standby after a
  session: the same camera at the same mode resumes without powering up or moving the lens (first frame 100 ms
  instead of 870). 1465 (mk_ispgeneric.py): H10ISP's general process-frame receiver waited ~2 s at every session
  stop for completions of selector 42 that our kernel never sent; now each request is completed at once (mode
  switch: camera stop to start 2.6 s -> 0.13-0.5 s). **1577 (mk_lingerrace.py, 2026-12-22):** a start of the *other*
  camera that came while the old session was still on its way down did not end the standby (it looked once, before
  its wait), gave up after 1.5 s ("the camera is busy") and iOS opened the camera again after 2 s without a frame:
  Time-lapse, main -> front, 4.5 s of a black preview. The start now looks at the standby at every step of its wait:
  1.9 s from the tap to the picture. **1578 (mk_fdpool.py, 2026-12-22):** leaving any mode that runs both back cameras
  (Photo, Portrait) took 2.3 s more than leaving a one-camera mode: H10ISPFrameReceiver::stopReceive of the telephoto
  stream waited its whole 2001 x 1 ms. Its face-detection pool took id and buffer size from the channel info
  (0x10d, +0x74 / +0x78), which we left at zero; pool 0 is the wide camera's metadata here, so its 10 buffers went
  out as metadata of wide frames to a receiver that does not know them, and never came back to their own. Channel
  1's info now names pool 15: the 10 wait in the queue and go back at ReturnAllUnusedBuffers(1). StopCamera(1) to
  StopCamera(0): 2320 ms -> 18 ms; Photo, main -> front: the picture 2.1 s after the tap (was about 4 s).
  **1579 (mk_camgaps.py):** with sweetfps=1 the display driver prints `SWEET CAM: N pictures in M ms; panel periods
  between them: one A, two B, three C, more D`: the swaps that brought another camera surface, in panel periods since
  the last one. Even 30 frames a second is "two" every time; Photo and Video show 16-45 % of the gaps as one/three
  pairs although the frame tick skips nothing (open, see below). **1580 (mk_camstart2.py, lv_act_late,
  lv_cam_deadwait):** the back camera's start waited 0.3 s for the lens to glide to its start code, and every start
  waited 100 ms for a frame boundary on the other camera's path, which carries no frames. The glide now runs in the
  live loop while frames already come, the dead path gets 2 ms. First frame after the start: back cold 666 -> 400 ms,
  back after front 766 -> 300 ms, front after back 466 -> 333 ms; the line `LV CAM: start: of the path:` splits it.
  **1581 (mk_camhot.py, lv_cam_hot):** a switch between back and front was a whole power cycle (park the lens 0.35 s,
  rails and clocks off, the other start waiting for that, its sensor library read again, everything up again). All
  modules are powered in every session anyway: the start of the other camera now leaves a request, and the session's
  thread goes on with the other sensor; libraries stay in memory, the front camera's loop parks the back lens step by
  step. The picture after the flip tap: back 1.0 s, front 1.4 s (was ~2 s). **1582 (mk_ringfree.py):** the camera
  froze after some dozens of mode changes (the ISP still ticking, the UI at 12 frames a second): the GPU pool was
  full, the scaler found no room for its 8-bit preview picture and every transfer into the packed preview surface
  failed. The ring of five such pictures is given back after 5 s without a transfer, but a surface made by
  sweet_surface_create_physical also has the table's reference, which nothing dropped: each pause of a packed preview
  left 15 MB behind. They are now retired (sweet_surface_retire_physical); three tours of all modes end at the pool
  level of the first (207 MB, 172 MB with the camera closed; was +15 MB a pause). **1583 (mk_poolkeep.py,
  lv_pool_keep_mb=24):** in Video and Slo-mo mediaserverd's 28-41 capture frames took pool memory up to its end
  (267-272 of 277 MB) and the ring, which comes after them, could still find none; 4:2:0 frames now stop 24 MB
  before the end (a frame without pool memory costs a copy). **1584-1586, even preview frames (2026-12-22):** Photo
  showed 16-50 % of the gaps between preview pictures as pairs of one and three panel refreshes, Slo-mo lost a quarter
  of its 60 pictures a second, although the frame tick skipped nothing. CoreAnimation shows a queued picture at the
  refresh its display time names and wakes the render server a quarter of a refresh before it; here that swap reaches
  the display driver 12-16 ms after the vsync tick, the presenter thread needs 1-3 ms more, and the MDP's flush fell
  within a millisecond or two of the panel's frame start, on either side by chance. 1586 (mk_camhold.py,
  lv_cam_hold_us=4500, lv:camhold): a swap that brings a new 4:2:0 picture less than 4.5 ms before the panel's frame
  start waits until the start is past, so it is always the next frame that takes it; other swaps are untouched.
  Photo: 0-0.7 % uneven gaps (429 of 429 "two" in a 20 s window; 50 % with lv:camhold 0 in the same boot); Slo-mo: 543
  of 543 pictures one refresh each, none replaced unseen (was 305 one / 90 two / 90 unseen). Movies in Safari go
  the same way: of ~1100 pictures in 18 s, 219-224 were replaced unseen (720p60 H.264, 360p, 1080p HEVC; 144 for the
  upright 720p), none with the rule, all by the MDP without a copy. 1585 (mk_camlatch.py):
  the SWEET CAM line counts by the panel's frame starts (tick - sweetfb_lock_us), not by the tick: with the tick as
  the base a swap near it fell on either side whichever frame took it, which once made a tick 12 ms after the frame
  start look like a cure. 1584 (mk_camgenlock.py, lv_cam_genlock, lv_cam_genlock_us=8000, lv:camphase): at each
  start of frame the live loop compares its moment with the panel's vsync tick and makes the sensor's frame a few
  lines longer or shorter (frame length register; an eighth of the error a frame, 2 % at most, the exposure leaves
  that room): the sensor runs 0.1 % off the panel otherwise and the phase walks through a refresh in ~9 s. Error
  +-0.5 ms on both cameras; with it Slo-mo has no repeated picture and the tick takes no sensor frame twice (11
  in 45 s without). **1587 (mk_telecache.py, lv_tele_cached):** Video with the telephoto still skipped frames at
  the source: the tick's work was 21 + 11 ms of 33. The telephoto's frame is the middle half of the wide picture
  enlarged twice, and it read that picture through the surface's kernel mapping, which for pool memory is
  write-combined: every load goes to the DRAM by itself. It now reads through the pool's cacheable view (the
  window's lines dropped from the cache first, the CPP writes behind it), and so does the depth feed. The telephoto
  step 10-11 -> 3-5 ms a frame; Video 27.7 frames a second with 20+ skipped in 10 s -> 29.9 with none, uneven gaps
  20-30 % -> 3.5 %; kernel_task in Photo ~250 % -> ~160 %, in Video ~190 % -> ~100 %. Twelve minutes of camera off
  the charger (Photo 5, Video 4, Portrait 3 min; before -> after 1584-1587): Photo 3.32 -> 3.17 W, all CPU 402 ->
  307 %; Video 3.14 -> 2.99 W, 296 -> 207 %; Portrait 3.83 -> 3.73 W, 355 -> 275 %; hottest sensor 57-62 C and
  level the whole run (60-67 C before), no frame timeout. **1588 (mk_panofast.py, lv_pano_fast=7), Panorama at 30:**
  Panorama gave 22 frames a second with a third of the sensor's frames skipped: the second stage of its pipe took
  43-47 ms a frame (noise reduction 13, enlargement to 4032x3024 21, then 9 ms to write the 18 MB result out of the
  cache on one thread), the first 34 (develop 16, two flushes and the dark fade 17). Three changes, a bit each: the
  result is written out by the band threads (9 -> 2 ms); the first stage does not drop its buffer from the cache
  before the develop (nothing is dirty there); and the scaler, which Camera asks for a small copy of every 12 MP
  frame, reads a source that is ordinary cached memory where it is instead of copying all 18 MB first (frames above
  16 MB do not come from the GPU pool). With the first two 27.3 frames a second, with all three 30.0 and no frame
  skipped (stages 26 and 29.5 ms; the enlargement itself 21 -> 11 ms once the copy no longer takes the DRAM).
  The pipe's log line names the parts of both stages. (30.0 with the Gold cores at 1747 MHz or more; when the
  camera's heat cap holds them at 1113 MHz the second stage is 34 ms and Panorama gives 26-28.)
  **1589 (mk_ringwait.py, lv_m2s_await), the preview no longer trembles on movement:** in Slo-mo every picture
  reached the panel one refresh after the other and still the picture trembled whenever the phone moved. The preview
  goes through the scaler's ring of 8-bit pictures, and CoreAnimation shows a picture 2-4 frames after it was written
  (40 ms on average from the write to its swap, 59 at most measured); with the three the display holds, a picture
  is busy for 6-7 frames at 60 a second. The ring had five and skipped only those the display held, so the scaler
  wrote over pictures that still waited in the queue: the panel showed a later moment in an earlier picture's place.
  Now a picture is kept from its write until its swap (200 ms at most) and 40 ms after it, and the ring grows on
  demand to twelve (when the pool has no room: the one that waited longest). Written over while waiting, of 1800
  pictures: 18-40 with eight in the old order, 12-33 with eight protected, 7-15 with twelve at mode switches only,
  none in steady Slo-mo. A new picture starts black. Two counters are logged: pictures written over, and packed
  camera surfaces the display had to show as themselves (0-1 in a tour of ten modes). lv_m2s_first_ms=N is a tool:
  the first picture after a pause stays on the panel for N ms, for a screenshot.
  **1590 (mk_hotlinger.py), black preview after a quick switch:** the hot switch of 1581 leaves a request and sets
  the standby's abort flag; the standby began by clearing that flag. A request that came between the end of the
  stream and the start of the standby (iOS stops one camera and starts the other ~60 ms apart) was slept through for
  up to 4 s; iOS gave up after 2 s, reopened the camera and asked again, and the new camera then streamed nothing:
  a black preview in every mode until the next switch (3 of 6 tours at Time-lapse -> front camera, with and without
  1589). The standby is now neither entered nor continued when the other camera is asked for: 4 of 4 tours clean.
  **1591 (mk_nopacked.py, lv_fb_nopacked), no frame of stripes over the preview:** a packed 10-bit preview surface is
  shown as the 8-bit picture it names; when that picture went back to the pool before the surface had its swap the
  display showed the packed memory itself: one frame of stripes over the whole preview in Video, Slo-mo and
  Time-lapse. It went back when the pool had no room for one more picture of the ring (Video keeps the pool full,
  and since 1589 the ring asks for more on demand: then every picture the display did not hold was given back, eight
  bare surfaces a mode), and when the first pictures of a mode with another size replaced the old ones. Now, with no
  room, the ring takes the picture that waited longest, and a surface that names nothing is shown as the last 8-bit
  picture once more (or its layer is left out when the size differs). Bare surfaces shown: 0 in four tours, two
  Slo-mo runs and the regression. In 100 s of steady Slo-mo no picture is written over while it waits (the 12-31 of
  the first 1800 are the pauses of the mode switches, the same with a larger pool reserve: lv_pool_keep_mb stays 24).
  **1592 (mk_twinvalue.py) + userland patch_packedattach.py (glpacked), the blurred transition in the 10-bit modes:**
  while the mode or the camera changes CoreAnimation hands the preview's surface to OpenGL ES as a picture, for the
  blurred snapshot it lays over the preview. For the packed surfaces of Video, Slo-mo and Time-lapse the GL stand-in
  refused (4-6 times a switch), so those modes had no blur: the new mode's first frames were seen as they came, and
  after a tap on a mode of the other camera the old camera's picture stood upside down for a moment (Camera turns
  the layer at the tap, the stream stops later). The stand-in now asks the kernel which 8-bit picture stands for the
  surface (values "lv-twin-ask" / "lv-twin") and fills the texture from it. Refusals 0; the upside-down picture in
  the first screenshot after the tap: 1 of 9 switches (before: about every second one); screen frames in the second
  after a start as before but for Slo-mo's (50 against 60, with the Gold cores held at 1113 MHz).
  **Userland patch_packedlazy.py (glpackedlazy) and patch_scanfirst.py (glscanfirst), the same transition:**
  filling such a texture costs 7-11 ms for the BGRA picture and 13-64 ms for the upload, and at every switch into
  Video, Slo-mo or Time-lapse CoreAnimation attaches the new session's first four pictures - and draws none of them
  (the full call trace of a switch: each texture bound once, for the attach). What it needs is the answer. An
  attach now only notes the texture and the surface's id; the picture is made when the texture is found bound at a
  draw or is put into a framebuffer, and a texture deleted, attached again or given other contents is forgotten.
  The six frames from a session's first attach, in the middle of the fade: 184 -> 103 ms (31 -> 17 ms a frame, the
  worst 68 -> 26; four switches each, runs q22e44 / q22e56). The snapshot of the way back is now made from the
  preview's picture of that moment, not from the first one of the session.
  That way back (Video -> Photo) then showed black where the blurred snapshot belongs, at most switches; before, at
  some. The snapshot is a surface the window server makes for itself, 1125 x 2000 out of the 16:9 modes (1125 x
  1500 out of Photo): big enough for the kernel to give it GPU pool memory when the pool has 9.5 MB in one piece,
  and a pool surface that big was taken for a display frame - its picture went to a spare scanout surface that
  nobody shows, and CoreAnimation read the snapshot's own memory: zeroes. (With `glsnaplog=1`, run q22e53: the two
  snapshots without a copy into their own memory are the two black ones.) The display's surfaces are drawn frame
  after frame, a snapshot once: the first frame drawn into a surface now goes into its own memory, scanout
  surfaces are used from its second frame on. Frames held 300-500 ms after the tap, five switches: live picture,
  blurred snapshot, cross-fade into the new mode; none black (run q22e58; before, with the lazy textures: 13 of 21 in five runs).
  The zoom button of Time-lapse (1x <-> 2x restarts the camera) makes the same 1125 x 2000 snapshot: the preview was
  black 220-360 ms after the tap (run q22e40, the user's "first frame with artifacts" there); now the blurred
  snapshot, 8 held frames of 8 (run q22e63).
  **In a dark room (patch_lumaboost.py, `glluma=1`: as before; the refresh in patch_packedlazy.py):** all of the
  above was measured with the display bright. Under 20 nits CoreAnimation switches its luma boost on (function 66,
  a lift of the dark tones for the OLED phones of a list; the last draw of every frame, the whole screen) and then
  hands the display no layer at all: the window server composes the camera's pictures itself, and a layer comes
  back to the display only as many frames after an interruption as that lasted. Auto-brightness goes there in a
  dark room in about 45 s (the backlight's steps in the log, 0x479 down to 0x29). The lazy textures were then drawn
  after all (program 137/139 into the blur's framebuffers, "made at its draw"), and drawn again when the camera had
  written its next picture into the same surface: to OpenGL ES an attached texture is the surface's memory, so
  CoreAnimation attaches once. The copy made at the first draw showed the session's first four pictures over and
  over. A texture that has its picture now stays in the list with the surface's seed and gets the new contents in
  place when it is drawn with another seed ("made again at its draw": 10-12 times in four switches, run q22e81).
  The boost itself does nothing here: CoreAnimation's OpenGL ES renderer has no shader for it, and the panel is an
  LCD. The window server's environment now has CA_DISABLE_LUMA_BOOST=1, CoreAnimation's own switch. Brightness bar
  at its minimum, six frames of the fade into Video, four switches: 230 ms with the boost (7 of 8 first pictures
  drawn by the window server, 11 drawn again), 108 ms without (none drawn; runs q22e90 / q22e91).
  The build with it by default: 96 ms; `glluma=1`: 204 ms, 7 of 8 drawn, 12 drawn again (runs q22e92 / q22e93).
  How it was found: the slow fades came only in boots where the sensor hub lists the light sensor (it is missing
  in most warm boots: an open fault of the sensors), which looked like a matter of temperature or of the time the phone
  had been off; `lv:snsfake`, iOS's temperature readings and idle time were each tried and ruled out.
  1466 (mk_torchlevel.py): PM660L takes the torch target
  current only at enable; a new level now switches the channels off, writes it and on again (90 mA after 15 mA:
  sensor gain 0x188 -> 0x9f, as a fresh 90 mA start). 1467 (mk_vencqp.py, lv_venc_qpmin/qpmax): Venus' VBR got the
  bit rate alone and swung to its maximum QP (P frames of 3 KB, an I frame of 25 KB, PSNR ~23 dB against the input,
  found by dumping the stream to the host); it now gets iOS's soft QP range (18..41) through SESSION_QP_RANGE
  (0x2005008): steadier sizes, PSNR 26-27 dB on a noisy dark scene, no smearing. Open: some recorded frames
  repeat the previous one (frame-to-frame difference 0 while the torch was lit), the Time-lapse movie writer
  crashes in nebulad (AVOfflineVideoStabilizer teardown after its stabilization failed), the microphone level is
  low (RMS 16-66 in a quiet room at the analog gain's maximum).
- **Recorded video at 30 frames a second (2026-12-16, xnu 1471).** It ran at ~22 (encoder pts 33 or 66 ms apart);
  the ISP delivered all 30, mediaserverd dropped frames: its preview rotation (M2S, 2304x1296 window -> 1080x1920
  '420v') took 30-40 ms of wall time a frame. With the rotation skipped (DIAG, removed) the encoder got 30. Even an
  empty M2S call took ~12 ms: the four Gold conversion bands held every Gold core at kernel priority for ~12 ms of
  each frame, exactly when mediaserverd rotated the frame before. A faster rotation loop and M2S bands on Silver did
  not help (LEFTOVERS). 1471 (mk_ispgoldsilver.py) lets Silver bands follow any number of Gold ones and makes 1 Gold
  + 4 Silver the default (lv_cam_bands=1 lv_cam_ebands=4; conversion 14-20 ms a frame): 93 frames in 3.1 s, 91 of
  92 gaps 33 ms (run df1216a); 2 Gold + 4 Silver ~28 a second, 1 Gold alone ~26. lv_cam_bands=4 lv_cam_ebands=0:
  as before. Tools: lv_m2s_log=3000 (every transfer), sweetprof=mediaserverd during a recording.
- **Zoom in the Camera's Video mode (2026-12-16, xnu 1472, open).** User test: the preview lags and shakes while
  zooming and after going back to 1x. Each zoomed preview frame is a scaled M2S rotation (2304x1296 window ->
  1080x1920), which took the per-pixel loop: ~152 ms a frame (run zm1216b). 1472 (mk_m2sscale.py) walks each
  destination row with a fixed source step, bit-exact with the old loop: 67 ms (run zm1216c); the rows split with
  four Silver kernel threads (lv_m2s_sbands=4, lv_m2s_swt=100 default): ~40 ms (runs zm1216d-g), ~25 preview frames
  a second while zoomed instead of ~6. Other points of the same user test (2026-12-16): Time-lapse
  preview jerky with doubled images, Slo-mo tears, Portrait preview lags, the lens (AF actuator) audible and the
  phone warm after 10 minutes of camera use.
- **Slo-mo tears and the Video/Slo-mo torch (2026-12-16, xnu 1473-1474).** The flash button's "on" in Video and
  Slo-mo sends H10ISP op 0x603 (level 0..255 at +12), which the kernel did not know: the torch stayed dark (run
  sm1216b). 1473 (mk_isptorch603.py) lights it at that level (run sm1216c). With the torch switched during the
  Slo-mo preview, frames showed the old picture below the new one along M2S's tile rows. A DIAG (removed) counted
  ~20 % of the preview rotations writing a surface the framebuffer had on the panel (scanned directly by the MDP):
  mediaserverd's preview pool takes a buffer again once CoreAnimation lets it go, whatever its use count (holds in
  category 0, 1 or both changed nothing; runs op1216a-c). 1474 (mk_m2sshown.py): a destination the framebuffer
  holds (pending, shown or just replaced; lv_fb_holds) is drawn in M2S's own buffer and copied into the pool's
  cached view at the end (~1-2 ms instead of ~30 ms of writing under the scan). 30 shots over three runs without a
  tear (sm1216f-h), recording 30 frames a second (df1216f). lv_m2s_shown=0: in place as before. Seen meanwhile: the
  camera regression script (run18) often finds a black home screen because the display turns off right after the
  unlock swipe (iOS dims to level 3 at the wake), and mediaserverd crashed once (sig 11, also on older kernels).
- **Zoomed Video preview within the frame budget; NEON in the kernel (2026-12-17, xnu 1477).** Zoomed in, 1-2 preview
  frames a second were dropped (runs zm1217a-b: M2S ~32 ms a frame, budget 33), and the preview stayed uneven for
  some seconds after zooming out. Band times (DIAG run zd1217a, removed) showed the scaling itself takes 15 of the
  28 ms; the rest was m2s_p3_pack, the 709 -> P3 conversion and 10-bit packing, 13-16 ms of one Gold core on EVERY
  Video preview frame, also at 1x. That is why the earlier rotation tries gained nothing. It now uses NEON
  (mk_m2sneon.py, LavenderNeon.cpp). NEON is safe in this kernel: every exception, from the kernel too, saves
  q0-q31, a thread switch keeps d8-d15. The loops need a file without kernel headers (the kernel has its own
  uint32x4_t) and the compiler's header directory (-idirafter, iokit/conf/Makefile.arm64). tests/m2sneon.c compares
  the bytes with the scalar loops natively on arm64 (workflow neontest). Run zn1217a: 1x 21 -> 15 ms, zoomed
  32 -> 24 ms, none over 33 ms (34-93 of ~300 before). lv_m2s_neon=0: the scalar loops.
- **Camera conversion with NEON and a real demosaic (2026-12-17, xnu 1478-1479).** The software ISP took the nearest
  2x2 Bayer cell for an output pixel: 1000x750 real samples behind 1080p video and 12 MP stills, stair-stepped edges
  and coarse colour noise. LavenderIspNeon.h (mk_ispneon.py) now uses every sensor sample: gain and gamma on the raw
  samples, bilinear demosaic, YCbCr, bilinear scaling; same statistics for exposure, white balance and AF (lenses
  lock at the same codes, 672-680). The first form (demosaic before the gamma, three gammas a pixel) looked the same
  and cost more than the scalar loop: kernel_task 163 against 135 % (runs in1217a-b). tests/ispneon.cpp compares the
  bytes with a scalar model in 28 frames natively on arm64. 1479 (mk_ispwait.py): the camera thread polled in
  delay(5) until the Silver bands were done, a Gold core spinning in every frame; it sleeps now, and the log has
  "camera bands:", each band's time. Same kernel, zoom script, runs iw1217a-b (new / old conversion): Silver bands
  6.4 / 7.4 ms in Video, 4.1 / 4.8 ms in Photo, Gold band 4.8-7.5 / 7.3-9.2 ms, kernel_task 118 / 148 % (the Gold
  clock moves between runs, so the band times are the firmer numbers). About 3 ms a frame outside the bands is cache
  maintenance of the raw frame and the images. The gain in fine detail is not measured: there is no sharp, finely
  detailed test scene. lv_cam_neon=0: the scalar conversion.
- **An upright video in Photos is composed by the display (2026-12-17, xnu 1489-1490).** backboardd turns each decoded frame
  into a 1080x1920 '420f' surface and gives it to the display under the UI. That surface was not in the GPU pool, so
  the CPU composed the two layers: 45 ms a frame, 12-14 frames a second. (The half drawn bars in the screenshots of runs
  rg1217r and rc1217a were not on the panel: the CPU composes into a back buffer and flips, but a screenshot takes about
  200 ms to send and the next frame was drawn into the buffer being sent. Fixed in 1492.)
  mk_vidpool.py takes backboardd's 4:2:0 surfaces from the pool, and the MDP composes them as it does the camera's.
  mk_m2sfull.py does the turn with its video-to-full range conversion in NEON: 16.4 -> 4.2 ms of work, on one core
  instead of five. Runs vp1217a-b: no frame composed by the CPU, 58-61 frames/s while a movie plays, 12 of 12 screenshots
  clean. Smaller videos: 1492 below.
- **Videos in the colours they were made in (2026-12-17, xnu 1491).** The display's VIG1, the CPU's composition and the
  M2 scaler took BT.601 and the panel's own primaries for every 4:2:0 picture. Video is BT.709, and the camera's previews are
  in P3 (Video's 8-bit twin, Photo's stream), while the interface is sRGB: Video's reds were a quarter weaker than Photo's.
  mk_fbmatrix.py reads the tags CoreVideo leaves in the surface (matrix, primaries) and picks the conversion by them, P3
  included. The surface has the matrix twice: in the attachments and in a field of its own that IOSurfaceGetYCbCrMatrix
  returns. CoreAnimation goes by the field, CoreVideo expects the kernel to keep both the same, and ours did not: what the
  GPU drew of a BT.709 video came out as BT.601. Each "LV COLOUR" log line is one new kind of picture. lv_fb_matrix=0: as before.
- **Small videos, a video alone on the screen, 720p60 (2026-12-17, xnu 1492).** Tested with a page of six silent videos
  (360p to 1080p60, H.264 and HEVC, both matrices, turned and upright) with eight known colours, the same colours in CSS
  beside them. (1) When the player's buttons fade, iOS gives the display the video alone; the CPU drew that, 16-27 ms a frame,
  and nothing drew the bars: the boot console showed through. The MDP now takes it, VIG1 over the mixer's black border.
  (2) The decoder's '420v' surfaces come from the GPU pool from 240 lines on (it was 1000), so a video that is not scaled
  can be scanned. (3) The M2 scaler writes the source's tags into its 4:2:0 destination: CoreAnimation had it tagged P3
  although the scaler converts nothing. (4) Its same-size, unturned video-to-full range copy in NEON: 10 -> 4 ms.
  Runs vs1217a -> vs1217c, h: a red of 200,30,30 was 224,5,28 in the page and 186,12,32 in the app switcher, now 199,30,28
  and 201,30,30 (all eight colours within 4 levels, 2 in the switcher); no frame composed by the CPU with any of the six,
  in the page or full screen; 720p60 lost 40 of 600 frames, now 0-1 of 120.
- **The camera through the sensor's colour matrix, less colour noise (2026-12-17, xnu 1493-1494).** The ISP code had white
  balance and gamma but no colour correction: the sensor's filters overlap, so colours were pale. mk_ispccm.py reads the
  matrices of the phone's own tuning libraries at run time (vendor partition, the module that is fitted, front and back),
  chooses by the white balance, fades to 70 % in the dark and adds sRGB -> P3 for Photo's stream, all in one 3x3 step
  in LavenderIspNeon.h (tests/ispneon.cpp: 28 frames byte for byte). On a colour chart (simulated) the mean error falls from
  18 to 5 dE. A matrix amplifies colour noise, so mk_ispcnr.py smooths chroma where neighbours differ by less than the
  noise at that gain: at the top of the gain range the measured chroma noise was Cb 13-18, Cr 5-9 levels without it, Cb 4-6,
  Cr 2-3 with it (runs cc1217p1, cn1217p1; the scene before was 9 times brighter). Cost: 0.7 ms a frame at 1504x1128.
  lv_isp_ccm=0, lv_isp_cnr=0 (percent): off.
- **The preview's pictures are not rewritten while shown (2026-12-17, xnu 1495).** Short black dashes, 16-64 pixels in one
  row, in Slo-mo's screenshots, each ending at a 64 byte boundary: the turn zeroes a cache line before it fills it, and the
  reader found it so. The ring of three 8-bit preview pictures was used in turn with no look at the display; at 60 frames
  a second there was no margin. Five now, those on the panel (or in a screenshot being made) skipped.
- **User test of 2026-12-17 evening (xnu 1496-1499).** (1) Time-lapse movies of 3 frames would not play. Each frame
  is a still, but Time-lapse sends no StillImageCaptureNow (0x21c): its trigger is op 0x12a, seen in no other mode, so
  the still buffers waited the 1 s timeout every time: a frame every 3 s instead of every 0.5 s (CAMTimelapseSettings'
  first interval, read from CameraUI). 1496 (mk_isptlcap.py, lv_isp_tlcap) takes 0x12a as the capture command.
  (2) Slo-mo recordings broken: with 3 coded buffers at 60 frames a second the encoder wrote over a coded frame the
  bundle had not taken 36-79 times a recording (same on the 1490 kernel); 1497 (mk_avehdrwait.py, lv_ave_hdrwait=40
  ms) waits for a header to clear. (3) Grey boiling noise in the dark and with the lens covered: the digital gain went
  to 64x on top of the sensor's 16x; 1498 (mk_ispdgmax.py, lv_isp_dgmax=2048) stops it at 8x. (4) Slow focus and the
  audible lens: climbs of 8 positions (0.8 s), first sweeps of 21-24 (2.1-2.4 s); 1499 (mk_afpeak.py, lv_af_peak)
  locks at the vertex of the parabola through the best position and its neighbours. Not a regression of 1491-1495:
  mediaserverd killed by jetsam in the background (footprint 77-90 MB against an inactive limit of 75 MB) after camera
  use, the same with the 1490 kernel (runs ab1217o, ab1217n). Not reproduced: Pano not saved (needs the phone moved).
  With 1496 a 45 s Time-lapse gives 23 frames and plays in Photos (pause button and -00:01 on the bar, run tp1217a).
  A frame comes every 2 s, not every 0.5 s: CAMTimelapseController ignores its timer while it waits for the last
  capture's response (_ignoringTimerCallbacksWaitingForCaptureResponse), and each still costs about a second of GPU
  (the LVM line's "86 % at 300 MHz" overstates it: the share divides the second's cycles by the clock at the sample,
  and the GPU spent part of that second at 647) and CPU after its 30 ms in the ISP. GPU submissions in those seconds
  are backboardd's (263 in 5 s) with mediaserverd 28; nebulad and mediaserverd barely show on the CPU. Open.
- **Slo-mo preview (2026-12-17).** Nothing found that tears on a still scene: sensor 60 fps with 0 torn raw frames,
  display 60 fps, the preview turned by the M2S into its ring of 5 (1495) in 11.7 ms a frame (8.6 ms of NEON work,
  one thread). The user's tears only show while the phone moves: needs the eye, not screenshots.
- **mediaserverd memory after the camera (2026-12-17 night, xnu 1500-1505).** Diagnostics: SML line (1500, the
  ledger parts of a footprint), lv:vmmap NAME (1502-1504: IOKit mappings with physical addresses, the IOSurface views
  and the GPU buffers the process holds). Idle before the camera 52-55 MB; 90 s after Time-lapse + Slo-mo 90-91 MB
  against the 75 MB inactive limit: anonymous memory +2, compressed +8.6, IOKit mappings 18 -> 43 MB. Of those, 13.5 MB
  are four IOSurfaces iOS itself still holds (three 1080x1920 'p420', one 514x514); ten mappings (32 MB, ordinary RAM,
  fully resident: 2240x1260 and 1128x1504 4:2:0 sizes, one of 10 MB) are neither IOSurface views nor GPU buffers of
  the process: open. Found on the way: RedwoodGPU's kept buffers aged only when the program made a new one, so an
  idle program kept them for good (mediaserverd 16 buffers, 88 MB, after the camera). 1505 (mk_gpukeptage.py,
  lv_gpu_keptage): a thread call every 10 s lets go of those kept for over 60 s (run vm1217g: 134 MB at once, the
  rest within 70 s; camera opened again afterwards: photo, Slo-mo, Time-lapse fine). 1501 (mk_gpushare.py): the LVM
  line's GPU share over the cycles the GPU had.
- **mediaserverd trap after a Live Photo + mode switch (2026-12-17, pre-existing).** Photo shutter, then at once
  Slo-mo and record: mediaserverd dies with SIGTRAP in -[BWGraph stop:] ("timed out waiting for the capture graph to
  stop"), 4 of 4 times on 1505 and 2 of 2 on the 1495 kernel (runs bw1217a, bw1217b); the Live Photo encoder session
  ends with it ("client closed"). With mediaserverd's log on (applog_name) the timing changes and it did not happen;
  the log shows a Live Photo movie (BWQuickTimeMovieFileSinkNode) still "recording" 20 s after its shot. Open: why the
  Live Photo movie does not finish (the likely cause of the stop timeout). Thread samples of mediaserverd up to the
  trap (run bw1217e, sweetsample every 2 s): the graph's stop waits in _captureSession_stopGraph; the one busy capture
  thread is the video stabilisation node (BWVISNode -> BWVISProcessorController -> CMMTLCommandBuffer) whose Metal
  work runs in our LVMetal as memmove on the CPU. After a photo mediaserverd is at 130-280 % CPU for seconds (HEIC
  tiles, Live Photo movie, vImage scaling), the stabilisation falls behind and cannot drain within the stop timeout.
  Fixed in LVMetal (lvmtl_texture_iosurface_plane, boot-arg lv_mtl_planes=1): a plane of a two-plane 4:2:0 surface
  is an R8 / RG8 texture in the surface's own memory when its rows and offset are multiples of 64 bytes (the camera's
  1440x1080 and 1504x1128 frames: 1472 / 1536 bytes a row); other planes are still copied, logged as "copied".
  Tests on kernel run-50151033520: userland 50161151503 15 of 15 photo -> Slo-mo cycles clean (runs mp1217a-c, e);
  the old userland 49965903522 trapped in the first cycle (mp1217d). mediaserverd's CPU right after a photo is about
  the same (190-280 % for ~4 s): the stabilisation no longer falls behind, the rest of the load is the still itself.
  Seen in passing, same on both userlands: the Video mode preview is black in screenshots while recording (open).
- mediaserverd's unknown mappings, solved (patch 1506: lv:vmmap names the user client behind each mapping;
  kernel run-50173252648, userland 50161151503, runs uc1218a/b). The 2560 KB x3 and 10240 KB mappings were LVMetal's
  staged copies of camera planes: gone with the in-place planes. The 4304 KB x3 are the three 1080x1920 'p420'
  surfaces iOS still holds (the views 1503 lists; a view's mapping is larger than the surface's pixels). Left: three
  GPU mappings (1024 + 2x384 KB) whose handles are gone but whose mapping stays in RedwoodGPUUserClient's set (Mesa
  closed the handle without unmapping it somewhere; 1.8 MB, not chased). Footprint after the long session
  (photo, Time-lapse, Slo-mo, home): 71 MB at 30-95 s (was 91; the limit is 75), back from 275 MB at the peak.
- **JPEG on the SoC's encoder block (2026-12-18, xnu 1510, lv_jpeg_hw, on by default).** The Live Photo JPEGs (1504x1128,
  30 a second) go to the SDM660's JPEG encoder (programming taken from the stock system's register trace, see
  ANDROID-CAPTURE.md session 2): our headers, the block's entropy-coded bytes; 7.3 ms a frame with the CPU asleep
  (NEON: ~12 ms of a Gold core). The block's fetch word as on the stock system read CrCb: bit 12 clear reads our CbCr
  (found with a full-size decode check, lv_jpeg_hw=2: mean |diff| Y 1.27, Cb 0.78, Cr 0.66 against the source).
  Photo preview, charger off, 60 s (two pairs, runs jp1218a-d): 3.35 / 3.38 W and 297-299 % CPU against NEON's
  3.57 / 3.59 W and 413 %. Only 4:2:0 full-range sources in the GPU pool while the camera streams; anything else, a
  timeout (the block then stays unused until the next boot) or a missing EOI goes to the NEON encoder.
- **Camera heat, Photo preview (2026-12-18, xnu 1507-1508).** Measured with the charger off, 60 s of a still scene
  (runs ht1218b-n): home screen 2.2 W, Photo preview 3.95 W (hottest sensor +7 C in that minute), Video preview 3.44 W.
  CPU in the Photo preview ~4.1 cores: the ISP's conversion ~145 % (kernel band threads), the Live Photo JPEGs ~70 %
  (strips in the kernel and on mediaserverd's threads), M2S ~20 % (half of it cache maintenance), CMCapture/vImage
  in mediaserverd ~75 %; the GPU idles. The colour noise filter costs 0.15 W (kept: dark scenes). Gold clock: half the
  time at 2208 MHz although the busiest Gold core is 40-55 % busy.
  - 1507 (mk_neonhoist.py): JPEG Huffman tables and the ISP's row counts in registers, the noise filter's neighbours
    unrolled; byte for byte the same (neontest), Silver bands 7.8 -> 6.9 ms; power within the noise.
  - 1508 (mk_cpucam.py, lv_cpu_cam_l=91): while the camera streams, the Gold governor stops at 1747 MHz unless a
    touch boosts it. Photo preview 3.95 -> 3.64 W, +2 C instead of +7 in the minute, 30 camera and 30 screen frames
    a second, no late frame (run ht1218n); photo -> Slo-mo cycles clean (ht1218o). lv_cpu_dvfs_up=90 alone: no gain.
  - Left: the ISP on the GPU (1454, removed: one GPU ring shared with the UI, <= 30 frames/s) could take ~70 % CPU
    off the 30 frames/s modes; needs the shader brought up to today's colour pipeline (1493-1498).
- **The preview's quarter turn with NEON (2026-12-17, xnu 1488).** Without a zoom the M2 scaler moved the frame's bytes one
  at a time on a Gold core. LavenderTurnNeon.h moves 16x16 blocks, a cache line by 64 rows at a time, asks for the next
  tile's source lines early and zeroes whole destination lines instead of reading them (tests/turnneon.cpp, 44 cases byte
  for byte). Photo's 1504x1128: 3.8-4.7 -> 1.7 ms of work a frame; 1080p in Slo-mo: 11 -> 7.6 ms (runs fk1217s, ts1217c).
  Slo-mo: the Gold cores' work 4632 -> 3917 million cycles a second, 54.5 -> 56.5 frames/s (one pair, tn1217a-b). The
  battery current of the same pair was lower by 180-330 mW, but two boots of one kernel differ by up to 180 mW, so only
  Slo-mo's is above the noise. What is left of 1080p's 7.6 ms: the P3 colours and 10-bit packing 4 ms, cache
  maintenance of the packed surface 1.4 ms, the turn about 2 ms. The packed surface is not what the display shows (it
  scans the 8-bit picture); it is kept because a composited frame would read it.
- **JPEG blocks with NEON (2026-12-17, xnu 1485).** In Photo iOS makes a JPEG of every preview frame for Live Photo
  (1504x1128, 0.7-0.8 MB, 30 a second); the scalar encoder was more than half of the kernel's work there (profile
  rm1217a). LavenderJpegNeon.h does rows of full-range 4:2:0 units, byte for byte the scalar output (tests/jpegneon.cpp:
  30 pictures and tables, also with ASan). An encode 22.5 -> 12 ms; in Photo at 1x the Gold cores' work 5066 -> 3471
  million cycles a second (-31 %), their mean clock 2.09 -> 1.43 GHz (runs rm1217a, jn1217a). lv_jpeg_neon=0: off.
- **What is left in Photo (profile mp1217a), not done:** mediaserverd 165 %: a half is our M2 scaler and JPEG called from
  it, the rest mostly CMCapture's frame statistics and vImage reading the frame through the GPU pool's write-combined
  mapping. A cacheable mapping would save about 8 % of the total, but the GPU writes such surfaces too (LVMetal) and
  nothing tells the CPU side: stale reads. In Pano two thirds of the kernel's time is the 4032x3024 output it asks for.
- **Slo-mo without a black second (2026-12-17, xnu 1484).** 2000x1500 at 30, 60, 90 and 120 frames/s are four register
  tables of one sensor setup; to and from Slo-mo the driver switched the module off and on. Now the sensor takes the new
  table in standby (mk_camremode.py): 310 registers in 156 ms; first frame 0.2 s after the start instead of 0.87 s, and
  the 0.39 s wait for the stop is gone. 40 changes in runs st1217n1-2 without an error. lv_cam_remode=0: the old way.
- **The "200 ms stops" of the zoom tests were the test's screenshots** (each `shot` holds the screen about 200 ms: the
  long gap is always in the second before the next touch). Real stops while the dial moves: 60-150 ms.
- **No focus search while zooming (2026-12-17, xnu 1482).** iOS narrows its grid of focus windows with every step of
  the digital zoom; mk_afios.py took every new window set for a tap to focus, so the lens searched all the time the
  dial moved (four climbs in 3 s, run mz1217a), heard and seen. mk_afzoom.py: a set about the same middle in the same
  shape is a zoom, the lens stays; one climb half a second after the last set when the windows changed 1.5 times or
  more. Run az1217b: no search while the dial moves, one after each stop, the tap to focus searches as before.
  lv_af_zoomkeep=0: the old way.
- **Zoom in Photo and Video (2026-12-17, xnu 1481).** A zoomed preview is scaled and turned by the M2 scaler's
  filtered path: 23-26 ms a frame on five cores, kernel_task 380 % against 265 % at 1x, so that moving the zoom dial
  stopped the picture for 226-452 ms (run pz1217a). LavenderScaleNeon.h (mk_m2szoom.py) does it with NEON, chroma
  bilinear instead of nearest (no coloured squares when zoomed in); tests/scaleneon.cpp checks it. Photo, run
  mz1217a: 13 ms a frame, kernel_task 262 %, the longest stops while the dial moves 111-203 ms. Video, run mz1217v:
  24 -> 14.3 ms a frame, as at 1x. The stops that are left are not the scaler's.
- **Two owners of one piece of GPU pool memory (2026-12-17, xnu 1480).** A screenshot taken after a mode change had a
  camera picture (1504x1128 NV12) in the middle of its buffer (run pi12171). The pool's free list
  (TopazAdreno.cpp, topaz_gpu_pool_alloc / _free) had no lock, while several processes make and free surfaces at
  once. The damage had shown for long as "free of ... overlaps a free range" and "not inside a pool chunk" (in 221
  of 1919 saved logs); 1419 refused such ranges without finding the cause. 1480 (mk_poollock.py) adds the mutex: 0
  such lines in 4 runs of the script that gave 12 (pl12171-4), all pictures clean.
  Stress runs st12171-3: 120 mode changes, no such line, no crash. Open: mediaserverd crashed once at the first
  Photo -> Video change (pl12171; the same in sm1216d): captureSourceServer_handleReplyMessage sends a property's
  dictionary that has a freed value in it. Not reproduced in the stress runs.
- **Lens noise and AF (2026-12-16, xnu 1476).** On a still scene the AF does not hunt: over 90 s in Photo and
  Portrait it moved 6 times, each a short climb (8 positions, 0.8 s) when iOS asked on a mode switch (run pt1216e).
  The one long buzz was the first sweep of a camera start (23 positions, 2.3 s), and it ran on the sensor's first,
  still black frames (mean luma 3: steady, so the settled-exposure gate passed it), locking an arbitrary code.
  1476 (mk_afdark.py): no AF while the mean luma is below lv_af_minluma (default 10). The sweep now starts on a real
  picture (luma 100) and locks where the climbs later stay (672-688; run af1216a); recording 30 fps (df1216g).
- **Portrait preview (2026-12-16).** The Camera app's core-long burst on entering Portrait is
  CameraEditKit's lighting dial building its frame cache: -[CEKLightingFrameCache preloadBackgroundFrames] renders
  the lighting cube (CEKLightingCubeRenderer, DrawPlaneGlow: radial/linear gradients and A8 masks in CoreGraphics)
  for every dial angle (user stacks, xnu 1475, run pt1216d). It lasts ~3 s on the first entry only; entering
  Portrait again costs nothing (run pt1216e). After it the preview runs at the sensor's 30 frames a second with
  34-43 ms gaps, the same as Photo; the steady CPU is kernel_task's conversion and M2S rotation (m2s_scale420,
  ~17 ms a frame) plus mediaserverd ~50 %. The remaining "lag when moving" is the 30 fps sensor mode and the
  software pipeline's latency, not a stall; a GPU or hardware-ISP path would be the next step (see heat).
- **Time-lapse movie plays (2026-12-16).** nebulad crashed after a stabiliser error (no Metal device in nebulad):
  fixed by a device for nebulad and the stabiliser's NIR made again (METAL-PLAN 2026-12-16). Open: in the played
  movie view a band showed the scene four times, squeezed, with a yellow tint, and a teal block of stripes - every
  recorded video, playing or paused. Fixed by xnu 1470 (2026-12-16): backboardd gives the video to the display as
  its own layer (a 1080x1920 '420f' surface it rotates with M2S, made with 4 bytes an element, 4352 bytes a row);
  SweetFramebuffer's fit path drew it right under the UI and then its 32-bit pass drew it again over everything,
  planes read as BGRA. Found with screenshots of both kinds: the panel's (1080x2340) had the band, backboardd's own
  composition (1125x2436, e.g. with gltrace) never; the layer's memory was clean (DIAG lv:surfdump). Runs fx1216a,
  tl1216n, rg1216d clean.
