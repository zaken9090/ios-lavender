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

Still to read (disassembly of H264H8.videodecoder and of the kext's externalMethod table in the kernelcache):
the field layout of the 0x110 and 0x858 structs, output sizes, the async message format (surface index,
POC/timestamps, error flags), and what SetParameter/GetParameter (`kAppleD5500SetScaling`,
`kAppleD5500SetVRAType`, `kAppleVXD393EnableIOFence`, `kAppleD5500EnableRVRA`) send, if anything.
Tools: scratchpad `stubres.py` resolves dyld-cache stub islands (ipsw `dyld disass` runs out of memory),
`sites.py` lists the IOKit call sites with their selector and sizes.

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

## Stage 2 result (xnu 1323, mk_venus2.py, kernel run-48135835945, 2026-12-08)

`lv_venus=6`: run vd5 - "TEST DECODE PASSED": a built-in H.264 stream (4 frames 128x128, baseline) decoded by
Venus, all 4 NV12 frames bit-exact with ffmpeg's decode (CRC32 of the frame and of the Y plane), EOS and the
whole teardown (STOP, RELEASE_RESOURCES, SESSION_END) clean. NV12 out: stride 128, UV right after 128 lines.
What it took (runs vd1-vd4):
- The decode core's GDSC under software control. With HW_CONTROL (as Linux sets it) the firmware hung at its
  first core job ("VenusCoreCtrl: SID_1 = 0x0", then no EBD, no answer to STOP). Boot-arg `lv_venus_hwctl`,
  default now 0.
- Core clock root GPLL0/4.5 = 133 MHz (`lv_venus_rcg`, default now 0x508; XO alone did not cure the hang but
  the firmware boots 3x faster). All 20 Venus streams in the SMMU (`lv_venus_nsid`, default now 20).
- Output buffers in dynamic mode (BUFFER_ALLOC_MODE). Static SET_BUFFERS for OUTPUT is refused ("Invalid 2
  buffer"). FRAME_SIZE is for the input only.
- The firmware raises SESSION_SEQUENCE_CHANGED (0x1000003, data sufficient 0x1000001) on the first IDR and holds
  the frame until SESSION_CONTINUE. Reference outputs come back with flag READONLY (0x200) and are freed by
  RELEASE_BUFFER_REFERENCE events (0x1000006) later.
- Internal buffers for 128x128: SCRATCH_1 160 KB + PERSIST_1 148 KB; 18 outputs required (hold count).
The per-frame times in the log (22-34 ms) are the polling loop (IOSleep(1) per check, firmware debug log on),
not the decoder; real throughput needs the IRQ (SPI 287) and the debug log off.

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
