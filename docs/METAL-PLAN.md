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
  lv_metal_procs (default AegirPoster,SpringBoard,mediaserverd since the camera change); a nil init elsewhere made QuartzCore retry forever and backboardd stopped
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
- 2026-12-02, stage 3 step 1 (offline, userland/metal/spv2ir3): spirv_to_nir -> Vulkan-style prep (inline, remove
  non-entrypoints, vars_to_ssa) -> IO lowering -> explicit IO -> our a5xx lowering -> ir3_finalize_nir -> ir3 variant
  for gpu 512. All 27 NanoUniverse functions compile (5-550 instructions, e.g. aegir_saturn_fsh 550, aegir_display_fsh 5).
  Our lowering, because the a5xx back end (ir3_a4xx.c) has no global memory and no 16-bit memory/varying forms:
  - Metal buffers: Iridium turns each buffer argument into a UBO holding a 64-bit device pointer
    (PhysicalStorageBuffer). A pointer is defined as (SSBO slot << 32 | byte offset): load/store_global become
    load/store_ssbo(hi, lo); ir3 emits `ldgb g[rN]` with the slot in a register. The driver binds each MTLBuffer as an
    SSBO slot and writes (slot << 32 | offset) into the argument UBO. vulkan_resource_index -> flat index set*8+binding+1.
  - 16-bit: SSBO/UBO loads in 32-bit words (nir_lower_mem_access_bit_sizes, shifts for 2-aligned half data); half
    varyings passed as 32-bit (VS store_output widened, FS load_input narrowed after the load).
  - Textures/samplers: separate objects, flat binding set*8+binding (nir_lower_samplers).
  Not checked yet: the half derivative (spirv-val error) compiles without complaint, its result is unverified.

- 2026-12-02, stage 3 step 2 (code, not yet on the phone): the run-time path.
  - lvmtl (userland/metal/lvmtl.c/.h, built into libOSMesa by a Mesa patch the CI makes with mkpatch.py): its own
    freedreno screen + pipe_context (sysmem: a5xx emits graphics SSBOs for the fragment stage only, not in binning;
    all buffers of a draw are bound as one SSBO space), shaders from serialized NIR or from SPIR-V with
    specialization constants (lvlower.c, the lowering shared with spv2ir3), samplers/blend/depth CSOs, buffers with
    a persistent map, textures (Metal formats -> pipe formats incl. ASTC/ETC2), IOSurface import, passes (clears),
    draws (vertex pulling: no vertex elements; viewport y flipped for Metal's top-left origin, clip_halfz), flush+wait.
    LVMetal finds it with dlopen/dlsym (none: CPU path as before; boot-arg lv_metal_gpu=0 forces that).
  - The cache (tools/metalcache.py, format LVMC0002): per function the binding table (Metal buffer index per pointer
    slot, texture/sampler slots, embedded samplers), NIR built with the constants' defaults, and the library's SPIR-V.
    Local only (made from Apple's metallibs), into the payload as LVMetal.cache; xnu 1228 installs it as
    LVMetal.bundle/shaders.lvmc.
  - Function constants: NanoUniverse's shaders use 33 of them (aegir_luna_fsh: 156 instructions with defaults, 398 with
    one constant set), so LVMetal hooks MTLFunctionConstantValues' setters and the library's specializing calls
    (newFunctionWithName:constantValues:..., ...Descriptor...) to keep the values on the function; a pipeline then
    compiles from SPIR-V with Iridium's SpecIds (3 + index, defined flag 3 + 65536 + index).
  - LVMetal: buffers are gallium buffers; textures get a gallium texture at first GPU use (CPU writes uploaded);
    LVPipeline/LVSampler/LVDepthState hold CSOs; the render encoder records struct lvmtl_draw per draw (pointer UBO =
    SSBO slot << 32 | offset); commit runs the passes on the GPU and waits.

- 2026-12-02, stage 3 step 2 on the phone (runs mtc-mtk, kernel run-46854109735 = xnu 1229, userland 46859574482):
  - AegirPoster's sandbox lets lvmtl open the GPU (FD512); the cache loads; shaders are built on the phone in 1-22 ms
    (aegir_pass_vsh, starfield, star, earth, luna, threshold, post, sprite); commits of 3 passes / 5 draws all run on
    the GPU (64-95 ms a commit with the wait), no crash.
  - xnu 1229 (mk_surfbpe.py, boot-arg lv_surf_bpe, default 1): PosterBoard's targets are 1125x2436 'A008' surfaces
    (1 byte, rows 1152); RedwoodGPU shared only 4-byte surfaces with the GPU. Now 1/2/8-byte ones with 64-byte rows too
    (mth: no "some targets CPU").
  - Function constants: hooking MTLFunctionConstantValues' setters (also on MTLFunctionConstantValuesInternal) or the
    library's specializing calls made AegirPoster spin (mtd, mtg): removed. The functions seen so far have no constant
    values (no -baseFunctionConstantValues); the cache's defaults are used. Specialization from SPIR-V stays ready.
  - Not seen yet on screen: the lock screen's poster is "Collections" (the red-blue gradient is that poster, not a
    fallback); AegirPoster renders the Astronomy ("Planetarium") previews. In the poster gallery every preview is
    black, also of posters without Metal (Emoji, Colour, Collections): a PosterBoard snapshot problem of its own.
    AegirPoster sometimes stays busy (20-40 % CPU) without making textures or commits (mtk). Found with LVMetal's
    watchdog (lv_metal_watch, thread stacks when nothing is committed 15/35/55 s after the GPU path came up; run mtm):
    its main thread waits in xpc_connection_send_message_with_reply_sync under CoreLocation (CLCopyTechnologies...):
    locationd does not answer (idle, 0-2 % CPU). Not Metal: the Planetarium poster needs the location first. The
    editor of the poster then waits for its first frame and shows black with no buttons. Why locationd hangs
    (sweetsample=locationd + tools/ksym.py, run mtp): its main thread makes a CLMescalSigner (FairPlay "Mescal"
    signing, obfuscated) whose mach_msg to fairplayd.H2 blocks in ipc_mqueue_send_locked - the port's queue is full.
    fairplayd.H2 (xnu 1230 EXIT lines, run fp2) returns from main with status 0 right after start: it needs the
    IOKit user client com_apple_driver_FairPlayIOKitUserClient (Apple's FairPlayIOKit kext, device keys), which our
    kernel has not; launchd starts it again for the queued messages, 22 times a run. FairPlay is DRM with device keys:
    no stand-in. So the Planetarium poster cannot get past location here; Metal is tried on other users instead.
  - Ways to drive it: lv:swipe x y x y 1500 (long press) opens the poster switcher and launches AegirPoster; "+" opens
    the gallery; tapping a Planetarium card opens its editor (nothing is added without the "Add" button).

- 2026-12-02, first Metal picture on screen (runs prd5-prdd, userland 46896776559, kernel run-46871228587, cache with
  NanoUniverse + PridePoster + 8 MPSImage kernels): the lock screen's "Collections" poster is PridePosterExtension (the
  red-blue gradient was its look without Metal). Fixed on the way: device limits (maxBufferLength 0 made MetalKit mesh
  buffers nil, ModelIO threw), userDictionary/globalTraceObjectID, compute (kernels in the cache, lvmtl_dispatch,
  pipeline per threadgroup size, encoders in order at commit), 16-bit SSBO stores (32-bit words / atomics), images
  (written textures: image slot = Iridium binding | 0x80 in the cache, set_shader_images), MPS kernels (local Iridium
  patches: llvm.fmuladd/fma, IRIDIUM_ONLY to take single functions of MPSImage's metallib; metalcache lib:fn1,fn2),
  render pass resolveTexture (Pride draws into a memoryless target and resolves into PosterBoard's IOSurface: copied
  with a pipe blit). Now the poster shows a red-to-black gradient: Pride's frame through our GPU, not complete yet
  (no ribbons). Tools: lv_metal_thumb (read-back), uncaught-exception stacks, lv_metal_watch.

- 2026-12-02, compute on a5xx (runs prdl-prdp, cst1-csta): every Pride/MPS dispatch faulted the GPU (SMMU FSR 0x402, FAR
  0x41a800; reset; after 20 resets the UI stops). Self-tests in lvmtl (lv_metal_cstest=1: one-thread and 32x4x(9x23)
  kernels: SSBO stores constant/dynamic slot, atomics, image store, texture fetch) all pass; T9 (cstest>=2: the real
  MPS kernel F11H from the cache with Pride's parameters, R16F output, a render pass before) passes too - until its
  sampler is ClampToZero (cstest=6): FAR 0x41a800. a5xx compute reads the border colour table from a base freedreno
  never sets (a4xx has TPL1_TP_CS_BORDER_COLOR_BASE_ADDR; a5xx's register is not in the xml). lvmtl gives kernels a
  clamp-to-edge twin of border-colour samplers (texels past the edge only differ). Now no reset in a whole Pride run.
  Also: images at IBO num_ssbos + i (8 SSBO slots), lv_metal_compute=N (dispatch limit, default 0 until proven),
  debug lv_metal_ir3dbg (bit 31: wait + read back after each dispatch), userland CI keeps Mesa in the actions cache.
  Still: the Pride card stays black (next: thumbs of the ribbon pass with compute on).

- 2026-12-02, the particle kernels wrote nothing (runs cste-cstl, prdv): Pride's `setup` (and `updateParticles`) left the
  160 KB particle buffer empty and the GPU hung (no progress, SMMU FAR 0x0001d70affff0300). Self-tests T14-T17 (2048
  threads with setup's 64-bit address maths, ldgb through a pointer, setup's shape through lvmtl_dispatch with two
  buffers, a long program) pass; T18 (atomic and + atomic or, the form nir_lower_mem_access_bit_sizes gives 16-bit
  stores) hangs with FAR 0x1ffff0300: the Adreno 512 takes the atomic's data register and the register after it for
  the 64-bit address (data 0xffff0000; in setup the next register held 0x3ca3d70a). The upstream source order (data,
  dword offset, byte offset) and (byte offset, dword offset, data) both fault; the right encoding is not known yet
  (userland/mesa/freedreno-a5xx-atomic.patch + lv_metal_atomic=N keep the orders selectable, T18 runs only then - one
  order a boot: three hangs in a row took the phone off USB). Fix: lvlower.c turns those and/or pairs into load,
  merge, store of the word (two threads storing the two halves of one word at once could lose one; a thread writing
  its own record cannot). setup now fills the buffer (T12: 32768 words), a whole Pride run has no reset and the
  1125x2436 target shows diagonal bands in the thumbs. Real Metal atomics in kernels stay unsupported on a5xx.
- 2026-12-02, IOSurfaces with 64-byte rows: Pride's animation frames go to IOSurfaces it makes itself (BGRA8Unorm_sRGB,
  1125 pixels in rows of 4544 bytes); freedreno's import wants rows of gmem_align_w pixels (256 bytes) for the GMEM
  resolve ("surface N as 81: no", frames drawn nowhere). lvmtl draws to memory only, where the a5xx pitch registers
  count in 64 bytes: userland/mesa/freedreno-lvpitch64.patch + fd_lv_pitch64 set by lvmtl_init.
- 2026-12-03, the frame is right, not yet on screen (runs prdx-prez): the surfaces Pride draws hold the real poster
  (white ground with diagonal ribbons in the flag's colours, and a dark variant: read back by the CPU after the commit).
  Pride presents them itself (-[CAMetalDrawable present], not through the command buffer); QuartzCore's
  layer_private_present_impl puts the surface into the CAMetalLayer's image queue (CAImageQueueInsertImage succeeds)
  and gives the drawable up a second later (-didPresentAtTime: 0), and the render server never attaches one of those
  surfaces (eagl attach log, runs pret-prey). Two things learnt on the way:
  - the lock poster here is "Collections" (CollectionsPoster, the red-to-blue gradient; it uses Metal only through
    VideoToolbox's transfer kernels), and the striped Pride poster in the gallery's editor is CoreAnimation's own:
    the same picture without LVMetal (run prex2). Pride's Metal frames belong to something not on screen in these runs
    (most likely its wake / unlock animation), so "not shown" is not yet a bug of ours.
  - VideoToolbox's VTMTSComputeFunction (CollectionsPoster) needs three things Iridium lacks: a static initializer with
    branches (a switch over FourCCs), texture indices that are function-constant expressions
    ([[texture(expr)]], air.location_index = a global the initializer computes) and loops with several exits.
  Tried and removed (did not change what is on screen): an IOSurface sublayer per CAMetalLayer showing each presented
  drawable, the lv-gpuw value and a seed bump after the commit, eagl re-copying attached surfaces whose seed moved.
  Kept: boot-arg lv_metal_calog=1 (who makes the surface textures, CAMetalLayer / CAMetalDrawable calls, the layer).
  VideoToolbox kernel, first steps (local Iridium, not in this repo): loops with several exits (lower-switch,
  fix-irreducible, unify-loop-exits before structurizecfg), air.pack / air.unpack for unorm rgb10a2, 4x8, 2x16, a
  pre-pass for branchy static initializers (a switch over FourCCs is not flattened yet). The existing cache rebuilds
  byte for byte the same. Still open: constant expressions as operands (LLVM value kind 10), texture indices from
  function constants (to be evaluated per specialization at run time).
  2026-12-03 later: VTMTSComputeFunction now translates to SPIR-V (3.5 MB) and compiles with spv2ir3, with these
  local Iridium changes: a branchy static initializer is called at the start of the kernel and inlined (structurized
  with it), integer types of odd widths (i2 from a narrowed switch) live in 32 bits sign-extended, reads through a
  null / inttoptr address (paths the function constants rule out) are undefined values, a load through a select of
  two constant-buffer pointers is a select of two loads, float -> bool conversion, fmin3 / fmax3 / fmedian3.
  What is left before CollectionsPoster's transfers can run (plan):
  1. texture indices from function constants: each such index in the AIR is `defined(FC n) ? FC n : -1` (FC n's
     global is named ..._MTL_FC_INIT_<n>_...): Iridium writes "function-constant": n into the binding, the cache
     keeps it, LVMetal takes the index from the pipeline's constant values;
  2. bindings past the cache's and the A512's limits: 44 textures and 30 samplers (26 embedded) with Iridium slots up
     to 74; after specialization only a few are left, so lvlower (at run time, after spirv_to_nir with the constants)
     packs the slots still used into 0..15 and LVMetal binds by that table; the cache record grows (format LVMC0003);
  3. then CollectionsPoster with Metal (lv_metal_procs=...,CollectionsPoster) and its transfer results checked by eye.
- 2026-12-03, VideoToolbox's transfer kernel runs on the GPU (runs vta-vtp; CollectionsPoster, the lock poster):
  - cache LVMC0003: 64 textures / samplers, 32 embedded samplers, texture indices that are function constants
    (Iridium writes -(2000 + n), LVMetal takes the value); lvmtl_shader_spirv2 packs the slots the specialization
    leaves (44 textures / 30 samplers -> 1 texture, 1 image) and returns the map LVMetal binds by;
  - function constants: the values are read from the values object (-constantValueWithFunctionConstant:; the
    setter hooks that recorded them had been off, so no function ever got its constants) and, for functions the
    compiler service specializes, taken at -newSpecializedFunctionWithDescriptor: (lv_metal_spechook); up to 1024
    specialization constants (this kernel: 3 + 202 values + 202 defined flags; 256 cut half of them);
  - a big library (3.5 MB of SPIR-V) is specialized on a queue of its own (5-50 s on the phone; the main thread
    goes on, a dispatch is skipped) and the lowered NIR is kept in the process's temporary directory: the next
    start loads it in ~10 ms (VideoToolbox transfers once, on the main thread, right after the poster starts);
  - commitAndWaitUntilSubmitted (VideoToolbox's commit) was missing; IOSurfaces whose rows the GPU cannot take
    (R8, 650 pixels, 656 bytes a row) get a staged GPU copy, filled from the surface and written back after the
    commit; a dispatch whose used texture or image is unbound is skipped (it crashed CollectionsPoster in a loop).
  Result: the transfers write their output (394 of 512 samples, as their input), no GPU fault; the lock screen looks
  as before (these R8 surfaces are not the visible picture). lv_metal_specdump=1 prints a function's constants
  for spv2ir3 -m on the host.
- 2026-12-03, Pride with its constants (run pra): MPS kernels now get theirs (1 each), Pride runs as before, no GPU
  fault. Gallery of posters (runs gla-gld): with a Metal device in PosterBoard (lv_metal_procs=~Poster: every
  process whose name has "Poster"; boot-args stop at 608 bytes) the previews show their widgets (Planetarium's
  "no data", battery), not before; the wallpapers stay black. PosterBoard makes no Metal objects, and the Emoji
  poster (CoreAnimation only) never asks for a device: the black is the snapshot of the poster's scene, which the
  render server takes - next place to look (backboardd's offscreen snapshot path), not LVMetal.
- 2026-12-03, gallery previews, a step further (runs gle-glh, eagl glsnaplog=1): the render server draws scene
  snapshots into 1125 x 2436 surfaces PosterBoard and the posters make (each once, as a target) and their memory holds
  the colours afterwards (the Collections poster's red); none of them is drawn again by the render server, and the
  gallery's cards come from no IOSurface. Naming them GPU-written (kernel cache freshening for readers) changed
  nothing: removed. Next: what PosterBoard makes the cards of (CPU images from the snapshots?), with its own log.
  UI driving notes: lv:tap / lv:swipe take panel pixels (1080x2340); lv:power toggles (a second press may sleep the
  panel or open Siri); the editor of the current poster: long press, then tap 540 2165 and 290 1200.
- 2026-12-03, the switcher's cards tinted purple when ASTC is offered (runs asb-asl; userland 47118276160, kernel
  run-46871228587): not an ASTC decode or colour format bug. PaperBoardUI keeps the posters' snapshots as ATX with
  "pre-twiddled" ASTC (+[PBUIPosterVariantViewController snapshotFormat] = defaultATX, always). ImageIO's ASTCTwiddler
  takes MTLCreateSystemDefaultDevice() and its -newTextureLayoutWithDescriptor:isHeapOrBufferBacked: (MTLTextureLayout:
  size, alignment, watermark, copyFromLinearBytes..., copyFromTextureMemory...). With no device the writer stores the
  blocks as they are under the pre-twiddled tag ('astc') and the CPU reader "untwiddles" nothing: it decodes an empty
  buffer, every block the ASTC error colour ff00ff. The home wallpaper's blur for the switcher's cards
  (-[SBAppSwitcherPageView _createOrDestroyWallpaperOverlayView], style 14, PBUIBackdropCompositor on the CPU) was made
  of it: a flat (0.7 0.3 0.7). The GPU path was right all along (the blocks reach glCompressedTexImage2D as written).
  Fix: LVTextureLayout (LVMetalObjects.m) - the plain order GL takes, watermark 0, so files of processes without a
  device and ours are the same - and SpringBoard in the default lv_metal_procs (AegirPoster,SpringBoard): Metal has one
  device list per process, a device "for ImageIO only" does not exist. With a device SpringBoard's VideoToolbox scales
  the app snapshots on the GPU: MPSImage kernels D2F10H/V, D8F18H/V, F9H/V, U16P3F3H/V added to the local cache
  (52 functions). Checked: blur input 1370bc (was ff00ff), output 4d7eb3 (was b34db3), the home poster's average
  colour blue (was orange), switcher cards with their content, gallery as before, home bench 56.5 fps with / 56.6
  without the device in SpringBoard. Open: SiriUICore's orb shaders (siriChipVert: spv2ir3, compositeSphere: Iridium
  "unsupported LLVM value kind 0") are not in the cache - the orb draws nothing.
- 2026-12-03, SiriUICore's orb shaders (userland 47124598751, kernel run-47127091217, runs sra/srb): all ten
  functions SpringBoard takes are in the local cache now (62 functions) and its five pipelines compile on the phone
  (siriChip, sphere, compSphere/compositeSphere, shadowGen/shadow, quadGen/blitNearest).
  - siriChipVert: [[instance_id]] declared ushort; Iridium gave the 32-bit builtin to 16-bit code (invalid SPIR-V,
    spv2ir3 refused it). Local Iridium: the value is converted to the parameter's type, as for vertex_id.
  - compositeSphere reads its colour attachment ([[color(0)]] as an input, programmable blending). freedreno has
    framebuffer fetch for a6xx only. Local Iridium: an air.render_target parameter of a fragment function becomes a 2D
    texture with binding index -(4000 + n) whose texel at the fragment (texelFetch at FragCoord) is the value; LVMetal
    marks that slot in the draw (lvmtl_draw.fbtex) and lvmtl_draw binds a copy of colour buffer n blitted right before
    the draw (same format: an sRGB target reads back linear). Costs a batch flush per such draw.
  - xnu 1231: lv:hold KEY MS (a key held by the host); "lv:hold power 1500" calls Siri.
  - Not seen yet: the live orb. Siri is not switched on on the test phone - the long press shows the "turn Siri on"
    sheet, whose orb is a picture (no Metal draw in SpringBoard).

- 2026-12-07, apps without a GPU API (run ci1): Safari's image long-press (QR detection -> +[CIContext _singletonContext])
  crashes. CoreImage takes Metal when CIMetalCopyDefaultDevice gives a device, else GL - and on iOS it takes GL as always
  usable (wrapGLIsUsable returns 1, no CPU fallback). Without our GL stand-in (backboardd only) [EAGLContext initWithAPI:]
  is nil, so CI::GLContext::init calls a NULL entry of a zeroed macro context. Every app using CoreImage will do the same.
  lv_metal_procs=AegirPoster,SpringBoard,MobileSafari did not help: no "LVMetal:" line in Safari, the plugin was not
  loaded there (sandbox / entitlement path not checked yet). Fix belongs here: a Metal device in app processes with
  compute pipelines that run (CI kernels), or the GL stand-in in apps.

- 2026-12-13, vertex attributes ([[stage_in]]): the Live Photo stabiliser (VideoStabilizationV2 in mediaserverd) draws
  with vertex functions whose input is a stage_in attribute, described by the pipeline's MTLVertexDescriptor. LVMetal
  had only buffer-pointer arguments; freedreno fetched input 0 from vertex buffer 0, which was not there, and
  mediaserverd fell in fd5's vertex buffer emit at the first stabilised frame (run ph1213zk).
  - Iridium gives each attribute a SPIR-V input with Location = the Metal attribute index. lvmtl reads the lowered
    NIR's load_input instructions when it makes the vertex shader: input slot (= the driver's vertex element index)
    -> attribute index, and whether the function takes it as an integer.
  - lvmtl_velems_create(vs, attributes): gallium vertex elements for a pipeline (format, offset, stride, instance step
    from the descriptor's attribute and its buffer layout; integer data into a float input uses the scaled formats, as
    Metal converts it). The draw carries the elements and the buffers of setVertexBuffer:offset:atIndex: for the
    layouts' indices (lvmtl_draw.velems / vb / vb_offset).
  - A draw whose vertex function has inputs but no elements, or a missing buffer, is skipped with one line
    ("lvmtl: draw skipped") - never passed to the driver.
  - Checked on the phone (run ph1213zl): the stabiliser's nine pipelines get their vertex elements, mediaserverd
    no longer falls in the draw.
- 2026-12-13, buffers on IOSurfaces: the stabiliser then repeats the picture's last rows into the padding rows of
  its output with a kernel that works on the pixel buffer's IOSurface as a MTLBuffer (-newBufferWithIOSurface:, a
  MTLDeviceSPI method; without it CMImaging's device wrapper threw "unrecognized selector" and mediaserverd aborted).
  LVBuffer can sit on a surface now: contents = the surface's memory, the GPU works on a copy. The command buffer
  fills the copy before the encoder's kernels (after flushing and writing back what it drew to staged textures so
  far) and copies it back after its work, like the staged textures. Two whole-surface copies per use: fine for the
  Live Photo movie's frames; a direct import of the surface's memory as a gallium buffer would save them (needs the
  CPU cache kept in step in both directions).
- 2026-12-13, the still-photo denoise node's shaders (NRFV3 bundle; host side only, nothing of it run on the phone
  yet): it draws with the kernel pyramid_downsample and RemixDenoise_vert, DenoiseChroma_frag, RemixLuma_frag,
  DenoiseRemixLumaChroma_frag, DenoiseLumaDenoiseRemixChroma_frag; the kernel and the last two did not translate.
  All six translate, lower and compile to ir3 now, also with their function constants set (spv2ir3 -m -s), and are
  in the local cache (84 functions: `metalcache.py all8.cache ... --base all7.cache default.metallib:<the six>`; the
  78 old functions' NIR and the old libraries' SPIR-V byte for byte as before).
  - Imageblock of a kernel (local Iridium): memory of the threadgroup, one element per position
    (air.imageblock_data(position), sized by the encoder's setImageblockWidth:height:). What the two kernels of the
    bundle do with it (the IR read): a thread stores into the elements at f(its position in the group) - pyramid:
    (2x, y) and (2x + 1, y), luma at +0, chroma at +4 - all meet at a barrier for imageblock memory, and the one
    thread whose element is (0, 0) writes a member of the whole block into a texture
    (air.write_imageblock_slice_to_texture_2d: the element of the slice pointer goes to the texel given, here
    f(position in the grid), the block around it). No thread reads an element. So no threadgroup memory is used: a
    thread keeps what it stored in variables of its own (value, position, "stored" flag) and, at the slice write -
    whose "my element is (0, 0)" condition is taken as true in every thread - writes its own elements at the write's
    texel + (element - element of the slice pointer), inside the texture only. The barrier is dropped. Iridium checks
    the shape (elements only stored or sliced, whole-block write alone under that condition, texel and element the
    same shifts / products of the grid and group positions) and refuses any other. Assumed, not checkable: every
    element the group stores lies in the block the encoder sized; cut at the texture's edge as Metal does.
  - Also local Iridium: a texture handle put into a struct value (kept symbolically; the two fragment functions
    leave it unused); `getelementptr T, array variable, n` as the array's element n (they fill a local half[25]);
    a written texture read or written at 16-bit coordinates gets 32-bit ones (ir3's image offset maths).
  - lvlower.c: a kernel's slots are always packed (before: only past the A512's limits). The map then tells LVMetal
    which declared textures a specialization leaves unused (pyramid_downsample: luma or chroma by two function
    constants, only those bound), and there is no empty slot below the used ones (LVMetal skips such a dispatch;
    Iridium's slots start past the buffers' binding 0).
  - Self-tests (lv_metal_cstest): T21 the size of a written texture asked in a kernel (the pyramid kernel compares
    with it before it writes; ir3 getsize on the image's texture state), T20 threadgroup memory + barrier (ir3 stl,
    ldl, bar, fence; not needed by these kernels, for Metal threadgroup variables; last, it may hang).
  - New to the A512 in these shaders (no function of the old cache has them): gather4r/g with and without offset
    (the kernel: 115 gathers through a pixel-coordinate nearest sampler), getsize of an image, and in the fragment
    functions samgq, getlod, getinfo (Iridium's sample with a variable offset), sam.o, rndne.f, min.s/max.s. The
    half derivative (dfdx/dfdy of a half) is still as noted on 2026-12-02.
  - Not done: FuseLumaBand_Frag and its three siblings (arrays of textures, render target inputs);
    blackSubtractAndAddingContrast (the same imageblock shape: translates and compiles, but reads its read_write
    texture - ldib, never run on the A512 - so it is not in the cache); air.is_null_texture stays "unbound"
    (the remix functions' skin and sky masks are never used).

- **The camera's HDR fusion runs (2026-12-19, cache all17, userland after 03e3930).** Until now an HDR photo was its
  metered frame alone: iOS's still noise reduction failed while it got its memory, kept the failure, and every burst
  after it came out green. Four causes, one behind the other:
  1. `-[MTLTexture buffer]` was nil and a texture on a buffer was a copy. iOS writes a level as R16Float and reads the same
     memory as R8 or RG8. Now such a texture is the buffer's own memory (`lvmtl_texture_buffer`, `lv_mtl_linear=0`: copies).
     freedreno orders work per resource, not per memory: `mem_order` keeps what was written through which view and submits
     before another view reads it. This must happen when the work runs; at recording time it was wrong (dark picture).
  2. 43 of the noise reduction's 52 functions were not in the cache. Six needed `tools/irfix.py`: texture arguments kept in a
     local array and indexed at run time, a select or phi of pointers, memset.
  3. Atomics in device memory (6 functions): the SSBO slot in a register faults on the A512, a slot in the instruction
     works. lvlower.c makes one atomic per slot, each behind a test.
  4. The levels begin at multiples of 32. The A512 writes there, but samples from the multiple of 64 below: coloured stripes
     and every edge twice. An odd level now begins 32 bytes later; rows are multiples of 64, so nothing overlaps that
     did not before.
  Method worth keeping: minimum, maximum, mean and the first bytes of two rows of every texture a pass reads and writes,
  printed right after the pass. The fourth cause was plain from the rows: each began with the end of the row before.

## Stage 3 next: running the shaders (plan)

- Iridium needs libLLVM at run time (bitcode reader), too big for the phone. So the translation runs on the host:
  a cache tool walks the metallibs of the restored rootfs (Apple files, local only, never committed), runs mtl2spv +
  our lowering and stores serialized NIR (nir_serialize, after our lowering, before ir3) per function, keyed by the
  metallib function HASH. mkpayload puts the cache into the local payload (not the repo).
- LVMetal at newRenderPipelineState: looks the vertex/fragment functions up in the cache, deserializes the NIR and
  hands it to our freedreno gallium (PIPE_SHADER_IR_NIR create_vs/fs_state), which compiles ir3 at run time as for GL.
  A missing function keeps today's behaviour (clear only, logged).
- Draws: render encoder state -> pipe_context (framebuffer from the attachments' IOSurfaces as for eagl, viewport,
  blend/depth from the pipeline, set_shader_buffers for the MTLBuffers, set_constant_buffer for the pointer UBOs,
  sampler views/states), draw_vbo with vertex pulling (no vertex fetch: shaders read gl_VertexIndex + SSBO).
- Then MTLBuffer/MTLTexture move to pipe_resources (shared memory now) and commit becomes a real GPU flush with
  completion handlers on the fence.
- 2026-12-10, **the driver and its kernels on by default** (xnu 1359 mk_metaldefault.py, LVMetalObjects.m; kernel
  run-48477920785, userland 48477921153). Found while looking at the unlock stall (GPU-PLAN): the switcher's cards
  behind were tinted pink again and app snapshots were flat (Settings' card one f2f2f7). Cause: lv_metal_plugin=LVMetal
  was a boot-arg no test script passed - no boot since 2026-12-03 21:13 had a Metal device at all, the 2026-12-03 fix
  (LVTextureLayout, SpringBoard in lv_metal_procs) was not in effect. With the plugin named the overlay is the
  wallpaper's blur (ASTC void colour 4d84b3, run mt1210a) but the card of an app just left was black: VideoToolbox
  scales the snapshot (IOSurface 1125 x 2436 BGRA -> 787 x 1705 through an R32Uint view) with VTMTSComputeFunction,
  and compute dispatches were off unless lv_metal_compute=N (run mt1210c: "1 dispatches", nothing written). Now:
  the kernel names LVMetal whenever the payload brings the bundle (lv_metal_plugin=0: none) and kernels run by
  default (lv_metal_compute=0: none, N: the first N). Runs md1210a-c, no boot-args: Metal named, the switcher's
  cards hold the apps' content, the cards behind have the wallpaper's tone, no GPU fault, no exit; home swipes
  57.3 fps with / 56.9 without (lv_metal_plugin=0), apps and switcher 57.8 / 58.2, lock and unlock 53.6 / 53.9.
  Idle with the display off (pw.ps1, 300 s settle + 180 s, one run each: pm1210a with, pm1210b lv_metal_plugin=0): quiet
  seconds 550 mW with / 521 without, inside the usual run-to-run spread (the first run 2 C warmer); no LVMetal process
  has CPU time in the quiet seconds.
- 2026-12-13, the camera's still through NRF (the real library: a metallib inside the dyld shared cache, not
  NRFV3.bundle's). From an all-green HEIC to the scene in its colours, in this order:
  - Embedded coord::pixel samplers (pyramid_downsample gathers with one): Vulkan has no gather or ConstOffset on
    unnormalized coordinates. Local Iridium declares them normalized and divides the coordinates by the level-0 size.
  - Fragment textures bound with setFragmentTextures:withRange: (and the other range setters) went to
    forwardInvocation and were lost: all range setters of the render and compute encoders added; a forwarded
    message is logged once per class and selector (a fixed line count was used up by one selector).
  - Blit encoder texture copies (copyFromTexture:sourceSlice:...) run on the GPU at commit, in order with the passes
    (lvmtl_texture_copy_box).
  - Every Metal fragment input was read flat (the provoking vertex's value): lvlower called nir_lower_io without
    nir_lower_io_use_interpolated_input_intrinsics, so ir3 got load_input (ldlv). NRF's quads were two flat triangles.
  - Magenta / green 16 px blocks (a NaN texel of the 252x189 level, spread by nearest upsampling): DenoiseChroma's
    5x5 neighbourhood comes from 12 gathers at run-time offsets -2..2, which Iridium moved into the coordinates
    (offset / size); at a texel centre the gather footprint flips with a rounding error, so some pixels got shifted
    neighbours, every bilateral weight 0 and 0/0. Now the Offset image operand (ImageGatherExtended), texel space as
    Metal. The rest (dark parts): the a5xx flushes half denormals, the noise thresholds there are denormal on Metal ->
    lvlower's lv_half32 (default 1) runs float ALU on halves in 32 bits.
  - Diagnostics: lv_mst=N (staged surface traffic with a 3x3 grid and impossible-chroma block counts, the still
    draws' textures and geometry, NRF's chroma targets read back through the GPU per encoder), lv_mtt=PREFIX
    (kernel dispatch trace), xnu lv_ave_chk=1 (impossible-chroma blocks in what AVE hands Venus). Photos decodes HEIC
    in software (the D5500 tile session does not open).
- 2026-12-16, time-lapse (nebulad): nebulad had no Metal device, so VideoStabilizationV2 failed (AVFoundation
  -11801) and AVOfflineVideoStabilizer's error path released its processor twice (nebulad crashed, the movie stayed a
  still poster). lv_metal_procs default now has nebulad. Its movie then had stripes of one colour: the cache's NIR of
  the stabiliser's fragment functions (all without function constants, so taken as cached) was made before the
  lvlower fix of 2026-12-13 evening (fragment inputs interpolated) and read the texture coordinates flat, one value a
  triangle; the luma function has a constant and was made at run time, so luma was right and chroma constant along
  each row. tools/metalcache.py --renir LIBS makes a cache's NIR again with the current spv2ir3 (local cache all13:
  all12 with library 5, the stabiliser, made again). Then the whole cache (all14: --renir, 87 functions, Aegir, NRF,
  Siri and particle fragment functions included): camera previews and photos as before (a green photo in one run was
  that boot's white balance, the preview was as green; the NRF halves on their own gave neutral photos, runs
  nr1216a-c). Aegir's and Siri's pictures with the new NIR are not looked at yet (no setting changed to see them).
- 2026-12-16 evening, the all14 cache hung SpringBoard: from the first run with all14 every boot logged "failed assert:
  nir_src_is_const(offset_src)" from SpringBoard's ir3 compile thread (ir3q0), and ir3_context_error ends in
  unreachable(), so that thread then spun on a core (SpringBoard 100-190 %, the kernel time in IPC message signing):
  black home screen after unlock in some boots, a warm phone and slower camera previews in the others (runs dr1216b-f,
  sb1216a: sweetprof=SpringBoard, the hot pc libOSMesa ir3_context_error+0xf0 with the mesa-symbols artifact). The
  shader is one of SiriUICore's orb functions SpringBoard preloads: the --renir NIR stored an undefined value to
  FRAG_RESULT_DEPTH. Local cache all15 = all14 with the NIR of SiriUICore's functions taken back from all13 (where they
  compiled; siriChipVert/Frag, shadowFrag, compositeSphere, blitNearest differed): no assert, SpringBoard ~25 % in the
  camera regression, unlock to the home screen (runs c15a-c). Open: why --renir broke those functions (Local Iridium
  output re-lowered by the current spv2ir3).

- **mediaserverd abort at boot in nir_deserialize (2026-12-16, userland 49910639997).** In about one boot of five
  since the night of 2026-12-15 mediaserverd died with SIGABRT in libOSMesa's nir_deserialize, called by LVMetal
  (runs nr1216c, hc1216a, sb1216a, zm1216c-d, af1216a). The path is the VideoToolbox NIR kept on disk
  (NSTemporaryDirectory()/lvmtl-HASH.nir, written by the background specialization so the next boot loads it at
  once): its name hashed only the function and constants, so a file written by an older libOSMesa was read by a
  newer one in another serialization. The name now also hashes libOSMesa's LC_UUID (LVMetalGPU.m): a new Mesa
  build specializes once and keeps its own file. Three boots with camera use clean (mu1216a-c).

- **Shaders read cut short: heap damage in every process with Metal (2026-12-17).** tools/metalcache.py --renir put the
  new NIR in the cache with the old blob's size. In the cache all15 41 of 87 functions were longer than their record
  said; nir_deserialize reads zeros after the end and, without asserts, writes past its index table
  (nir_serialize.c read_add_object). So: the mediaserverd aborts at boot were malloc's "free list checksum botch" in
  nir_deserialize's free (runs bk1217c, sw1217_60; the same place as in the entry above, whose stale files were not the
  whole cause), and probably the rare SIGSEGV on a freed value in captureSourceServer_handleReplyMessage (pl12171).
  The assert that made SpringBoard's compiler thread spin with all14 was such a shader too: the SiriUICore functions
  need not come from all13. Found with Mesa built on the host with AddressSanitizer: every function of a cache through
  nir_deserialize and ir3, each in a child process (41 bad, 0 after). Fixed: the size is written with the offset; the
  cache made again whole (local all16.cache); lvmtl_shader_create refuses a blob that ends early; the specialized
  shaders kept on disk end with a checksum, so a file cut by a hard reset is made again.

- 2026-12-19, gathers from texel centres (black strips in photos taken while recording, a jump along edges in 12 megapixel ones):
  NRF gathers its neighbourhood from the texel's centre. There the 2x2 footprint begins at a whole number, and an error in the last
  bit of the interpolated coordinate takes it one texel back. At 440x248 that happened in rows 59-61: the denoised row was a
  mix with the one above, and the remix doubled the place at every finer level (118-124, 236-250, 472-502). The fix of 2026-12-13
  only made the gathers of one pixel agree with each other. lvlower.c's tg4_nudge (boot-arg lv_tg4_nudge=0: off) moves the
  coordinate 1/64 of a texel on; it runs where the driver's shader is made, so cached NIR needs no rebuild. Afterwards no row of
  any level differs from its source by more than noise (userland 50507712206).

- 2026-12-20, mediaserverd killed every 12 s, the phone warm with nothing running (since 2026-12-19, the user's report): at its start
  CMCapture prepares everything the camera may need (FigPreloadShaders): ~92 shader variants, the portrait pipeline of 39 models,
  the inference networks. Then it goes into the background with a limit of 75 MB, had 82-104, was killed by jetsam, started again.
  It began when the 43 functions of the HDR fusion came into the cache. Two causes, both ours:
  1. ir3 keeps a shader's whole NIR for a variant that may be asked for later, ~0.4 MB each: 43 MB of heap. Now it is serialized
     after the initial variants and its body freed; a later variant works on the NIR read back (userland/mesa/
     freedreno-a5xx-packnir.patch, `lv_mtl_packnir`=1, LVMetal's processes only). 92 shaders: 43 -> ~5 MB.
  2. A buffer took and cleared its pages when it was made. Now at its first use (`lv_mtl_lazybuf`=1): the 1200 buffers of the 39
     portrait pipelines, which nothing reads or writes, cost nothing (40 -> ~1 MB).
  After the preparation mediaserverd stays at 54 MB; 0 kills, its CPU 100 -> 0 %.

- 2026-12-21, GPU stops during Portrait photos ("submission N not done after 2007 ms", recovered by a reset; the photo was still
  saved): in every boot, 3-17 stops per 2-4 photos, only while the photo's depth pipeline ran in a second mediaserverd thread
  (0 in 64 000 preview runs of the same kernels). Each stop was attributed to the kernel of the hung submission: 25 of 26 were
  our Gaussian pyramid kernel, the first run of a call far more often than repeats. At a stop the shader block only fetches
  and walks flow control (wave control, fetch and join counters tick; ALU and texture requests 0).
  Cause: ir3 (Mesa 25, tuned for newer Adreno) lets a branch land right on `(jp)end`; on the A512 a wave can then walk flow
  control forever. Found by elimination: a `(rpt5)nop` before every instruction (IR3_DBG_FULLNOP) gave 0 stops, then only
  before category-0 instructions, then only before the end (8 photos, 0 stops). A nop only before branches made it far
  worse (21 stops in the preview), only behind repeated instructions did not help.
  Fix: userland/mesa/freedreno-a5xx-enddelay.patch puts a `(rpt5)nop` before the end of A5xx compute programs (one per wave,
  no measurable cost). Default on, boot-arg `lv_endnop=0` turns it off. Checked on userland 50728595042: 4 boots, 10 portrait
  photos, 0 stops; with `lv_endnop=0` 2 boots, 4 photos, 3 stops. Ruled out on the way (each with its own runs, see
  LEFTOVERS): other submissions in the ring, branch stack depth, wave count, GPU clock and voltage, SMMU faults and TLB
  flushes, memory load, program preload, full sync everywhere, the old join rule, sync before predicates, integer texel reads,
  fp16 off.
- 2026-12-21, Portrait's blur on the GPU, where the time goes (`lv_metal_prof=SECONDS`, new: every kernel and pass submitted and
  waited for by itself, the sums by name; off by default). A picture took ~139 ms of listed work: our ksepGP7x7 36, the guided
  filter 27, the composite 15, the split 11, the masked blur 9, about 50 small ones. The group size does not matter (seven sizes tried by turns: iOS's
  16x16 is near the best). What did: a kernel's `constant` arguments were SSBO loads made by every thread, 5-6 ns a pixel each.
  They are constant registers now: `lv_params_to_consts` (lvlower.c) turns a load at a buffer pointer plus a constant below 128
  bytes into a read of UBO 1, where the dispatch puts a copy of the buffer's first bytes behind the pointers. A buffer the GPU
  wrote, or one with textures in its memory, gets the kernel with its loads left. `lv_params=0`: as before.
  ms a picture: guided filter 27.0 -> 11.5, composite 14.9 -> 9.7, masked blur 9.3 -> 5.3, alpha 5.2 -> 3.4; together 139 -> 124.
  ksepGP7x7 did not gain (about 200 texture reads a thread are its cost) and is now a third of the time.
  On the screen, the same userland, blur running (last 12 s): `lv_params=0` 7.4 frames a second, longest gap 150 ms; default 9.4, 119 ms.
  Then our own ksepGP7x7 (the 7x7 pyramid step): a thread walked 29 columns of seven texels, and on the large level that missed
  the texture cache nearly every time (32 ms; with one read of seven 12.8, with every read in the cache 18.3; larger groups and
  texelFetch gave nothing). `pyr7_locked` (lvmtl.c) runs the step as two kernels of a pixel a thread: seven texels across into a
  half-float picture of the output's width, then seven down, with the kernel's weights and sampler. Compared value by value with
  the kernel on 24 live pictures: at most one 8-bit step apart, in 0.1-0.4 % of the values. Level 0: 32.0 -> 8.9 ms, a picture's
  listed work 124 -> 98 ms. `lv_pyr7=0`: the one kernel. The yuv conversion runs in groups of 16x16 too (8x8 took up to twice as long).
  On the screen, the same userland, blur running (last 12 s): `lv_pyr7=0` 9.8 frames a second, longest gap 116 ms, GPU 72 % busy;
  default 13.3, 88 ms, 61 %. The GPU is no longer the whole limit: what is left is spread over a dozen kernels of 5-10 ms
  (split, composite, guided filter, masked blur, the lanczos scalings of 60 taps a pixel) and the waits between the commits.
  commit waited for the GPU inside the caller, so iOS's own work after a commit (Portrait: three commits a picture, no
  waitUntilCompleted, completion handlers) stood still meanwhile. Now commit returns when the work is with the GPU, as Metal's
  does: one queue waits for each commit's fence in order, copies staged pictures back to their surfaces and calls the handlers;
  waitUntilCompleted waits for that. `lv_metal_async=0`: as before. `lv_metal_stat=1`: a line every 2 s with the commits' time
  (work, GPU wait, copies back, handlers). Portrait on the screen: 13.7 -> 16.4 frames a second, longest gap 88 -> 68 ms, GPU
  62 -> 75 % busy; two photos, a Portrait photo, a panorama, a video and the mode tour as before.
  All camera modes toured: no timeouts, pictures right.
- The photo library daemon (2026-12-23). assetsd aborted four times at every boot (launchd then held it back) and the
  port had always logged it: its picture pipeline asserts at start that the phone has a Metal device. assetsd is in the default
  `lv_metal_procs` now; it asks the device for its feature profile and nothing else. Boots with it: 0 aborts, one start
  (before: 4 aborts, 5 starts); photos, a Portrait photo, video and the mode tour as before.
- Mesa's buffer cache in a program that stops drawing (2026-12-23). mediaserverd held 264 MB of GPU buffers on the home
  screen before the camera had ever been opened, and 57 MB after it was closed: 227 buffers of Mesa's bucket sizes
  (`cmd lv:vmmap mediaserverd`). Mesa looks at its cache of freed buffers only when another one is freed and leaves what
  was freed within the last second; iOS's preparation of the camera's effects after a boot (479 MB for half a minute)
  ends with all its textures given back at once, and then nothing is freed any more. `freedreno-botrim.patch`: a one-shot
  timer looks again FD_BO_TRIM_MS later, for as long as the cache has buffers. LVMetal sets it for its processes
  (`lv_bo_trim`, 3000 ms; 0: never); backboardd, which draws all the time and has no memory limit, only with
  `gl_bo_trim=MS`. mediaserverd's footprint before the camera 302 -> 52 MB, after it 108 -> 67 MB; with the camera on as
  before (Photo 295, Portrait 345, Video 126-168). Photos, a Portrait photo, video and the mode tour as before.
- The photo conversion service (2026-12-27). `com.apple.photos.ImageConversion` aborted in a loop (31 `sig 6` crashes in
  one live session on `q24f23.img`, spiking `ReportCrash` to 99 % CPU, Gold to 2208 MHz and 44 C) in the same
  `NeutrinoCore -[NUDevice_iOS initWithName:] + 612` -> `__NUAssertFailHandler` path as `assetsd` and `PhotosPosterProvider`.
  `~ImageConversion` is in the default `lv_metal_procs` now (`LVMetal.m`). A/B test (`imgconv1.img`, exact same payload as
  `q24f23.img` with only `cmdline` changed to append `~ImageConversion`): `exec com.apple.photos.ImageConversion` at
  `t=412270 ms` with 0 crashes across the session (before: 31 aborts).
