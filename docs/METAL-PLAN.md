# METAL-PLAN: Metal on the Adreno 512 (Mesa freedreno) for iOS 16.7.16

Why: Metal-only parts of iOS do not work without an MTLDevice. Seen so far: the lock screen's Astronomy poster
(AegirPoster, NanoUniverse renderer) aborts in a loop and PosterBoard shows its fallback gradient (GPU-PLAN
2026-11-28). The user asked for Metal (2026-12-02). Research notes: dump/metal-research.md (not in the repo).

## How iOS finds a Metal driver (checked in our 16.7 dyld cache unless marked)

- Metal.framework / IOGPU.framework (`registerDevices`) read two registry properties of the GPU accelerator
  service: `MetalPluginName` (bundle `/System/Library/Extensions/<name>.bundle`) and `MetalPluginClassName`
  (the device class). Missing keys: "bad MetalPluginClassName property (null)", "Zero Metal services found", nil.
- Apple's A11 driver: AGXMetalA11.bundle, class `AGXA11FamilyDevice`, `-initWithAcceleratorPort:simultaneousInstances:`;
  base classes in IOGPU.framework: `IOGPUMetalDevice` (`-initWithAcceleratorPort:options:`), `IOGPUMetalBuffer`,
  `IOGPUMetalTexture`, `IOGPUMetalCommandQueue`, `IOGPUMetalCommandBuffer`, encoders, heaps.
- Shader compiler plugin (MTLCompiler.framework): `MTLCompilerCreate`, `MTLCompilerBuildRequestWithOptions`,
  `...WithSerializedBitcode`, `MTLCompilerReleaseReply`, `MTLCompilerDelete`; it is handed AIR (Apple's LLVM IR).
  A paravirtual iOS VM driver (vphone, 2026) needed this plugin before backboardd accepted the device (research).
- Precompiled shaders: .metallib = AIR LLVM bitcode per function (format reverse engineered: MetalLibraryArchive,
  naga wiki). darlinghq/indium's Iridium (0BSD) translates AIR to SPIR-V; Mesa has spirv_to_nir -> ir3.

## The risk

Once Metal returns a device, QuartzCore, CoreImage, WebKit etc. may switch from our GL path to Metal; a partial
device would take down the UI. Every stage is behind a boot-arg (`lv_metal`, off by default) and hands the device
only to an allow-list of processes (the device's init returns nil elsewhere). QuartzCore stays on GL.

## Stages

0. Facts on the phone: which service/class `registerDevices` matches, which bundle/class it then loads, what the
   sandbox of PosterBoard/AegirPoster allows (iokit-open), with our kernel publishing the two keys (bundle missing).
1. A device that exists: our bundle (dylib built in userland CI) with a device class answering the MTLDevice
   protocol (name, limits, supportsFamily Apple2/3), queue/command buffer that complete at once, buffers in
   IOSurface/shared memory, textures as Mesa resources, present of a CAMetalLayer drawable as a clear colour.
   Target: AegirPoster stops crashing (no ReportCrash load), PosterBoard shows the poster's frame (clear colour).
2. Blits, real textures from IOSurfaces (eagl's import path), present through the existing display path.
3. Shaders: metallib -> AIR -> Iridium -> SPIR-V -> spirv_to_nir -> our lowering (pointers to SSBO + offset,
   no global memory on a5xx) -> ir3; first offline (cache keyed by the metallib HASH tag), then at run time;
   render pipelines, then compute. Target: AegirPoster draws the Astronomy wallpaper.
4. The compiler plugin and wider allow-list, process by process, measured (fps, memory) against the GL path.

Estimates (research): stage 1 one to two weeks, stage 2 three to six weeks, stage 3 two to four months.

## Progress

- 2026-12-02, stage 0/1a (xnu 1226 + 1227, userland/metal/LVMetal.m): with lv_metal_plugin=LVMetal the kernel names
  the plugin on IOAcceleratorES and installs /System/Library/Extensions/LVMetal.bundle from the payload. Metal's
  checks, in the order met: the bundle's NSPrincipalClass must be a subclass of the private _MTLDevice (made at load
  under it, objc_allocateClassPair, methods copied from LVMetalDeviceImpl) -> [[cls alloc] initWithAcceleratorPort:]
  -> MTLAddDevice asserts conformsToProtocol:MTLDeviceSPI (added at run time) -> _MTLDevice's own init must run
  (objc_msgSendSuper; else newDefaultLibraryWithBundle: crashes on a NULL library builder) -> CAMetalLayer wants
  extended-range formats: supportsFamily: answers Apple1-4/Common1-2. Gating: the _MTLDevice subclass exists only in
  lv_metal_procs (default AegirPoster); a nil init elsewhere made QuartzCore retry forever and backboardd stopped
  drawing (mt4), so other processes get a plain NSObject class and Metal passes the plugin over (UI on GL as before).
  Now (mt8): AegirPoster gets the device, loads its default library, asks supportsFamily Apple3/Apple6, then dies in
  its renderer as before Metal (nil inserted into an array): _MTLDevice's own newTexture/newBuffer/pipeline answer nil.
  Next: real objects - MTLBuffer (shared memory), MTLTexture (Mesa resource / IOSurface), MTLCommandQueue/Buffer,
  then render pipelines (shaders, stage 3).
- 2026-12-02, stage 1b (LVMetalObjects.m): buffers (memory), textures (own memory, or an IOSurface's for render
  targets; block-compressed ASTC/ETC2/EAC/PVRTC handled in size and copies - CLKUIMetalAtlas uploads ASTC), command
  queue / buffer (work at commit on the CPU: render passes clear their attachments, draws only counted), blit and
  compute encoders, placeholder pipeline/sampler/depth states. Run mtb: AegirPoster no longer crashes (no ReportCrash
  load), commits frames of 3 passes / 5-16 draws into PosterBoard's IOSurfaces (1125x2436 R8 and BGRA); the lock screen
  still shows PosterBoard's gradient (nothing drawn yet). Stage 1 target reached. Next: stage 3, shaders.
- 2026-12-02, stage 3 step 0 (offline, WSL): darlinghq/indium built (libvulkan-dev, LLVM 21); mtl2spv on NanoUniverse's
  default.metallib (AegirPoster's shaders) stopped at "unsupported function constant type half" - a half branch
  (Float16 spec constant) added to src/iridium/air.cpp (local patch, /root/lv-work/metal/indium) -> all 27 functions
  translate (aegir_*/classic_*/globetrotter_* vertex and fragment shaders: earth, luna, saturn, starfield, sun, post,
  display...). spirv-val: one error, OpDPdx on a half vector (Vulkan wants 32-bit derivatives). Capabilities used:
  Shader, Float16, Int8/16/64, ImageQuery, PhysicalStorageBufferAddresses (device pointers - the hard part on a5xx).
  Next: an offline spv -> spirv_to_nir -> ir3 (a512) tool on our Mesa tree (Mesa 25 has no ir3 command line).
