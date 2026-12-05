# UBWC on the Adreno 512 (a5xx): what the vendor blob programs

Source: libwrap captures of `ubwctest` on stock MIUI (Android 10, blob `V@415.0`, KGSL, gpu_id 512,
GMEM 0x44000), `dump/android-session/cap/cap/`. Decoded with Mesa 25.0.7 `cffdump` in WSL; the decodes are
`/root/lv-work/capture/dec/{small,full,quarter,full_zs}.txt` (cffdump line numbers below refer to them).
Flag-buffer contents come from the `.rd` buffer snapshots of `ubwc_small` (all buffers dumped), read with a
small rd parser (scratchpad `ubwc2/rdbuf.py`, not kept in the repo).

Test (`tools/android-capture/gles-test/ubwctest.c`): per frame pass 1 = clear + quads into texture A (RGBA8),
pass 2 = 9-tap blur of A into texture B, pass 3 = B into the linear EGL pbuffer (+ blended bar).
Captures: `small` 256x256, `full` 1080x2340, `quarter` 270x585 (pbuffer 1080x2340), `full_zs` = full + D24S8 on A.

Summary:
- The blob compresses **both** internal RGBA8 textures and the D24S8 renderbuffer, in GMEM and in sysmem.
  Only the pbuffer (window-like surface) is linear and uncompressed.
- A compressed surface is **one block per layer: flag buffer first, the TILE5_3 colour data right after it**.
  Colour layout is exactly Mesa's existing a5xx tiled layout. The flag buffer is placed in front of it.
- **Sysmem (BYPASS) rendering writes UBWC.** Pass 2 always runs in BYPASS with flags enabled.
- The texture descriptor carries **only the flag address** (BASE = flag buffer). Dwords 6-11 are zero, and the
  hardware finds the colour data at BASE + flag size.
- Pass 3 reads UBWC through the texture unit. `glReadPixels` from B uses the 2D engine (CP_BLIT) with
  FLAGS on the source.
- At allocation the blob fills the flag buffer with **0xff** from the CPU. No GPU flag clear is ever emitted.

## 1. Layout and formulas (RGBA8 and D24S8, cpp 4, one level, one layer)

```
pitch      = align(w, 64) * 4                      bytes  (64-px alignment, as fdl5 pitchalign for cpp 4)
color_h    = align(h, 16)                          rows   (as fdl5 heightalign for cpp >= 2)
color_size = pitch * color_h
flag_pitch = align(DIV_ROUND_UP(w, 16), 64)        bytes  (1 flag byte per 16x4-pixel block)
flag_rows  = align(DIV_ROUND_UP(h, 4), 16)
flag_size  = align(flag_pitch * flag_rows, 4096)
layer_size = flag_size + color_size                (4K multiple in all cases seen)
flag addr  = layer base      color addr = layer base + flag_size
```

| surface | pitch | color_h | color_size | flag_pitch x rows | flag_size | layer_size | evidence |
|---|---|---|---|---|---|---|---|
| 256x256 | 1024 | 256 | 0x40000 | 64 x 64 = 0x1000 | 0x1000 | 0x41000 (266240) | resolve: FLAG_DST 0x500070000, DST 0x500071000 |
| 1080x2340 | 4352 | 2352 | 0x9C3000 | 128 x 592 = 0x12800 | 0x13000 | 0x9D6000 (10313728) | FLAG_DST 0x5009f0000, DST 0x500a03000 |
| 270x585 | 1280 | 592 | 0xB9000 | 64 x 160 = 0x2800 | 0x3000 | 0xBC000 (770048) | FLAG_DST 0x5009f0000, DST 0x5009f3000 |
| D24S8 1080x2340 | 4352 | 2352 | 0x9C3000 | 128 x 592 | 0x13000 | 0x9D6000 | depth FLAG 0x5013f0000, data 0x501403000 |

Cross-checks:
- Every ARRAY_PITCH (RB_MRT, RB_MRT_FLAG_BUFFER, RB_BLIT_DST, RB_BLIT_FLAG_DST, TEX_CONST_3) equals layer_size.
- SurfaceFlinger's own UBWC target is listed as "1088 x 2352 RGBA_8888_UBWC" (`info/dumpsys-sf-before.txt`),
  the same alignment.
- Allocations (wraplog GPUOBJ_ALLOC) for texture A are 0x41000 (small) and 0xBC000 (quarter), equal to layer_size.
  In full the request is 0x9E0000, which is layer_size rounded to 64K.
- The D24S8 renderbuffer is allocated at exactly 0x9D6000.
- Texture B is always allocated 4K larger (0x42000, 0xBD000, 0x9E0000), with the flag buffer at **+0x1000**.
  The leading page stays 0x00 in every snapshot and is never referenced. This is allocator slack and the
  layout does not need it.

Flag buffer organisation, from the small dump after pass 1:
- The 4096 bytes are 4 groups of 1024 bytes. Each group holds 256 used bytes and then 768 bytes still 0xff.
- 256 used bytes = 16 blocks x 16 block-rows (the width is 256/16 = 16 blocks of the 64-byte pitch).
- So the flag buffer is tiled in 64-byte x 16-row tiles (1 KB), with 16x16-byte sub-tiles inside. This is the
  reason for the 64-byte pitch and 16-row alignment. The hardware handles the tiling; the driver only needs
  the sizes.
- Observed flag values: 0xff = initial (written by the blob). 0x13 = the solid clear-colour area. 0x17 = the
  gradient quads. 0x1b also appears in the blurred B.

Ambiguity: "rows align 16, then 4K" and "rows align 32" give identical sizes for every flag_pitch of 64 or
128 (w <= 2048). They can differ only for w > 2048. The align-16 form follows the 1 KB flag tile.

## 2. Render target registers per pass (full; small/quarter identical up to sizes)

| pass | mode | RB_MRT[0].BUF_INFO | PITCH / ARRAY_PITCH / BASE | RB_MRT_FLAG_BUFFER[0] ADDR / PITCH / ARRAY_PITCH | RB_RENDER_CNTL |
|---|---|---|---|---|---|
| 1 binning | GMEM | - | - | - | 0x01010089 (BINNING, DISABLE_COLOR_PIPE, FLAG_MRTS=1, FLAG_MRTS2=1, 0x8) |
| 1 per-bin fast clear | GMEM | 0x230 TILE5_2 | 768 / 0 / 0 (gmem) | - | 0x01010000 |
| 1 draws | GMEM | 0xa30 TILE5_2 (+0x800) | 768 / 10313728 / 0 | 0x5009f0000 / 128 (raw 2) / 10313728 (raw 0x27580) | 0x01010008 |
| 1 resolve per bin | GMEM | 0x230 TILE5_2 | 768 / 258048 / 0 | RB_BLIT_FLAG_DST 0x5009f0000 / 128 / 10313728 | - |
| 2 blur | **BYPASS** | 0x1330 **TILE5_3** (+0x1000) | 4352 / 10313728 / 0x501554000 (color) | 0x501541000 / 128 / 10313728 | 0x01010008 |
| 3 pbuffer | GMEM | TILE5_2, linear dst | - | 0 / 0 / 0 | 0x00000008 (FLAG_MRTS=0) |

Encodings:
- RB_MRT_BUF_INFO uses COLOR_FORMAT RB5_R8G8B8A8_UNORM (0x30) and COLOR_SWAP WZYX.
- Raw sysmem packet (full.txt 69908): `40e15285 00001330 00000044 00027580 01554000 00000005`, then
  `40e24304 01541000 00000005 00000002 00027580`.
- All flag PITCH and ARRAY_PITCH registers are bytes >> 6.
- In GMEM passes the blob still programs RB_MRT_FLAG_BUFFER[0] with the sysmem flag address and sets FLAG_MRTS
  in the binning pass, the clear and the draws. This is evidently harmless.

GMEM resolve (full.txt 3054, raw at 0x5009e9018):
```
RB_BLIT_FLAG_DST = flag addr, _PITCH = 2 (128 B), _ARRAY_PITCH = 0x27580 (layer_size)
RB_RESOLVE_CNTL_3 = 0x0000000f (TILED | 0xe)
RB_BLIT_DST = color addr (0x500a03000), _PITCH = 0x44 (4352), _ARRAY_PITCH = 0x27580
RB_BLIT_CNTL = BLIT_MRT0, CP_EVENT_WRITE BLIT
```
RB_CLEAR_CNTL at the resolve:
- **0xf1** (MASK 0xf | bit 0, RB_CLEAR_COLOR re-written) on every bin when there are several bins:
  420/420 in full (42 bins x 10 frames) and 30/30 in quarter (3 bins).
- **0x00** in small, which has a single bin.
- Bit 0 is undocumented.

Depth (full_zs, GMEM only):
- RB_DEPTH_BUFFER_INFO DEPTH5_24_8.
- `RB_DEPTH_FLAG_BUFFER_BASE = 0x5013f0000`.
- `RB_DEPTH_FLAG_BUFFER_PITCH = 0x13ac0002` = PITCH 2 (128 B, bits 0-10, >>6) | ARRAY_PITCH 0x27580 (bits 11-31, >>6).
- RB_RENDER_CNTL in draws = 0x0101c008 (adds FLAG_DEPTH | FLAG_DEPTH2). The ZS fast clear uses 0x0000c000.
- ZS resolve: BLIT_ZS, RB_BLIT_FLAG_DST = depth flag, RESOLVE_CNTL_3 = 0xf, BLIT_DST = 0x501403000
  pitch 4352, RB_CLEAR_CNTL 0x31.

RB_RESOLVE_CNTL_3 values seen:
- 0xf: gmem->mem UBWC (colour and depth).
- 0x4: gmem->mem into the linear pbuffer.
- 0x0: conditional mem->gmem restore of the **linear** pbuffer (RB_CNTL BYPASS bit, RENDER_CNTL FLAG_MRTS=0).
- **0x7 never appears.** Sysmem needs no resolve, and no UBWC surface is ever restored into GMEM in these tests.

## 3. Sysmem (BYPASS) writes UBWC: yes

Pass 2 in every capture is rendered in BYPASS mode (RB_CNTL 0x00020000, CP_SET_RENDER_MODE BYPASS):
- Target is TILE5_3, BASE = colour.
- RB_MRT_FLAG_BUFFER[0] = flag, RB_RENDER_CNTL FLAG_MRTS = FLAG_MRTS2 = 1.
- No resolve is needed.
- The result is sampled with FLAG in pass 3.
- Its flag buffer goes from 0xff to 0x13/0x17/0x1b (small, texture B after f0 pass 2).
- The blob's readback of B matches the pbuffer pixel (160,138,64,173), so the compressed data decodes correctly.

So Mesa's FD_MESA_DEBUG=sysmem path can use UBWC without any GMEM work.

BYPASS set-up order (small.txt 2247-2316):
1. RB_CCU_CNTL 0x2010f080, RB_CNTL BYPASS, LRZ_FLUSH.
2. PC_CCU_INVALIDATE_COLOR, PC_CCU_INVALIDATE_DEPTH.
3. PC/VFD_POWER_CNTL 1, WFI, **RB_CCU_CNTL 0x08000000**, CP_SET_RENDER_MODE BYPASS.
4. Window scissor / RESOLVE_CNTL_1/2 / RB_WINDOW_OFFSET.

The blob emits no clear in a BYPASS pass here (fbo B is not cleared by the test).

## 4. Texture descriptor (CP_LOAD_STATE4 SB4_FS_TEX, ST4_CONSTANTS)

| | full (B in pass 3) | quarter | small |
|---|---|---|---|
| d0 | 0x0c006883 | 0x0c006883 | 0x0c006883 |
| d1 | 0x04920438 | 0x0124810e | 0x00800100 |
| d2 | 0x20088002 | 0x20028002 | 0x20020002 |
| d3 | 0x1b0009d6 | 0x1e0000bc | 0x18800041 |
| d4 | 0x01541000 (= **flag** addr) | 0x00bf1000 | 0x00221000 |
| d5 | 0x00020005 | 0x00020005 | 0x00020005 |
| d6-d11 | 0 | 0 | 0 |

Field by field:
- **d0**:
  - TILE_MODE 3 (TILE5_3), swizzle XYZW, MIPLVLS 0.
  - FMT 0x30 TFMT5_8_8_8_8_UNORM, SWAP WZYX.
- **d1**: WIDTH / HEIGHT (1080x2340, 270x585, 256x256).
- **d2**:
  - PITCHALIGN 2: Mesa's `pitchalign - 6`, i.e. 256 B.
  - PITCH: **colour** pitch (4352, 1280, 1024).
  - TYPE 2D.
- **d3**:
  - ARRAY_PITCH = layer_size >> 12 (0x9d6, 0xbc, 0x41).
  - **TILE_ALL** (bit 27) and **FLAG** (bit 28).
  - MIN_LAYERSZ (bits 23-26) = low nibble of layer_size >> 12 (6, 0xc, 1). The blob just ORs in the layer size;
    for 2D this is meaningless. Mesa may leave it 0 (untested) or copy the blob.
- **d4/d5**: BASE = the **flag** buffer address, not the colour; DEPTH 1. The colour is implied at
  BASE + flag_size, so the TP must compute flag_size itself from WIDTH/HEIGHT. Mesa's flag_size must
  therefore match the hardware formula exactly. Over-allocating to be safe is not possible.
- **d6-d11** are all zero. On a5xx there is no separate flag address or pitch in the descriptor (unlike a6xx).

The same descriptor appears for texture A in pass 2. In full, BASE 0x9f0000 = A's flag.

## 5. Clears, flag initialisation and cache maintenance

- **Flag init**:
  - At allocation the flag area already holds 0xff before the first submit that uses it
    (small: A at f0 pass 1, B at f0 pass 2).
  - No GPU write precedes it, so the blob memsets it from the CPU. KGSL hands out zeroed pages, and B's
    unused leading page is still 0x00.
  - The colour data is not initialised.
- **Clears**:
  - GMEM fast clear per bin: RB_CLEAR_CNTL 0xf2 (FAST_CLEAR | MASK 0xf), RB_CLEAR_COLOR, BLIT event,
    RB_RENDER_CNTL FLAG_MRTS set.
  - There is no flag-buffer-only ("metadata") clear and no 2D/CP fill of the flag buffer.
  - Cleared areas get flag 0x13 through the normal resolve.
- **Between passes**:
  - End of a GMEM pass, after the resolves: `LRZ_FLUSH`, `CACHE_FLUSH_TS`, `UCHE_CACHE_INVALIDATE_MIN/MAX = 0,
    UCHE_CACHE_INVALIDATE = 0x12`, `CP_WAIT_FOR_IDLE`, `CP_SET_RENDER_MODE BYPASS`, `CACHE_FLUSH_TS`
    (small.txt 1810-1870).
  - End of a BYPASS pass: `LRZ_FLUSH`, **`PC_CCU_FLUSH_COLOR_TS`** (no DEPTH flush when there is no depth),
    `CACHE_FLUSH_TS`, `UCHE_CACHE_INVALIDATE 0x12`, `WFI`, `CACHE_FLUSH_TS` (small.txt 3800-3830).
  - Start of every submit: `UCHE_CACHE_INVALIDATE 0x12` + `WFI`. Start of every pass:
    `PC_CCU_INVALIDATE_COLOR` + `PC_CCU_INVALIDATE_DEPTH`.
  - This matches Mesa's fd5 `fd5_cache_flush` and sysmem_fini. No UBWC-specific event exists.

## 6. Reading UBWC back

- **Pass 3 (sampling into the linear pbuffer)**:
  - GMEM rendering (bins 192x320) with the TEX_CONST above (FLAG).
  - The resolve to the pbuffer is RESOLVE_CNTL_3 0x4, linear, RB_BLIT_FLAG_DST 0.
  - The decompression happens in the texture unit.
- **glReadPixels from fbo B**: one 2D blit (`CP_SET_RENDER_MODE BLIT2DSCALE`, `CP_BLIT OP_SCALE`) from UBWC to a
  linear staging buffer (small.txt 13320-13400):
  ```
  RB_2D_BLIT_CNTL = GRAS_2D_BLIT_CNTL = 0x86000000
  RB_2D_DST_INFO  = 0x30 (8888, LINEAR, WZYX), RB_2D_DST, RB_2D_DST_SIZE (pitch 256, array 128)
  RB_2D_SRC_INFO  = GRAS_2D_SRC_INFO = 0x1330 (8888, TILE5_3, WZYX, FLAGS bit 12)
  RB_2D_SRC       = colour addr, RB_2D_SRC_SIZE = pitch | ARRAY_PITCH(128*h) (32768 / 74880 / 299520)
  RB_2D_SRC_FLAGS = flag addr, RB_2D_SRC_FLAGS_PITCH = flag_pitch >> 6
  TPL1_A2D_SRC_TEXTURE_INFO (0x2000)  = 0x00501330
  TPL1_A2D_SRC_TEXTURE_SIZE (0x2001)  = WIDTH | HEIGHT << 15 (as TEX_CONST_1)
  TPL1_A2D_SRC_TEXTURE_BASE (0x2002/3)= **flag** addr (same convention as the texture descriptor)
  TPL1_A2D_SRC_TEXTURE_PITCH (0x2004) = colour pitch << 3 (0x2000 / 0x2800 / 0x8800)
  SP_A2D_OUTPUT_INFO (0x2040) = 0x181, UNKNOWN_2184 = 0x1
  2D-mode RB_MODE_CNTL 0x2, SP_MODE_CNTL 0xc, TPL1_MODE_CNTL 0x2d4
  before: PC_CCU_INVALIDATE_COLOR/DEPTH; after: PC_CCU_FLUSH_COLOR_TS, PC_CCU_FLUSH_DEPTH_TS, CACHE_FLUSH_TS
  ```
  - Mesa 25.0.7 a5xx.xml does not name 0x2000-0x2004; current Mesa main does.
  - Mesa 25.0.7's fd5_blitter writes neither the FLAGS registers nor 0x2000-0x2004.
  - RB_2D_DST_FLAGS is never used in these captures.

## 7. Bank bit / mode registers written by the blob (in every command buffer)

| reg | blob 3D | blob 2D | Mesa 25.0.7 3D / 2D |
|---|---|---|---|
| RB_MODE_CNTL | 0x42 (HBB field 1) | 0x02 | 0x44 / 0x04 (field 2) |
| TPL1_MODE_CNTL | 0x4d4 (HBB field 1 at bits 7-8, plus **bit 4**) | 0x2d4 | 0x544 / 0x344 |
| RB_DBG_ECO_CNTL | 0x100000 | | 0x100000 |
| SP_MODE_CNTL | 0x1e | 0xc | 0x1e / 0xc |
| RB_CCU_CNTL | GMEM 0x2010f080, BYPASS 0x08000000 | | 0x7c13c080 / 0x10000000 |

Notes on the table:
- KGSL answers HIGHEST_BANK_BIT = 14 (DT `qcom,highest-bank-bit = 0x0e`, field 14-13 = 1).
- UBWC_MODE (0x1b) is never queried. The blob only asks for 0x01, 0x02, 0x13, 0x15, 0x17-0x21, 0x23 (0x1000)
  and 0x24 (1).
- UCHE_MODE_CNTL and UCHE_DBG_ECO_CNTL_2 are not in the stream; the kernel sets them.
- **TPL1_MODE_CNTL bit 4 (0x10)** is the only non-bank-bit difference from Mesa: blob 0x454/0x254 vs Mesa
  0x444/0x244 after masking the bank bits. It is a candidate TP UBWC-decode enable. Unproven, but cheap to copy.
- RB_CCU_CNTL decodes (Mesa main fields) as follows:
  - GMEM: COLOR_OFFSET 256 and DEPTH_OFFSET 240, both QUARTER, i.e. GMEM 272 KB - 8*2 cores / - 16*2.
  - BYPASS: COLOR_OFFSET 64 = 32 * 2 SP cores (PC_POWER_CNTL = 1).
  - Mesa 25.0.7's values are for the a530 (1 MB, 4 cores). Mesa main's helpers hard-code 1024 KB for GMEM.
  - Not UBWC-specific, but the sysmem colour cache is what writes UBWC.
- Our kernel 1187 sets field 2 (hbb 15) to match Mesa. UBWC needs RB, TP and UCHE to agree, which is the case
  either way. Only scanout of UBWC by MDSS would need field 1 (`qcom,mdss-highest-bank-bit = 1`).

Other per-pass differences seen:
- RB_MRT_BUF_INFO bits 11-12 ("DITHER"): 0x800 in GMEM draws, 0x1000 in BYPASS and in pass 3. Mesa writes
  0x800 in GMEM and 0 in sysmem.
- These are not tied to UBWC in these captures.

## 8. Implementation checklist (Mesa 25.0.7 a5xx)

1. **Enable**:
   - `freedreno_resource.c` `get_best_layout()`: allow UBWC for is_a5xx behind a debug/env switch.
   - Allow it only for: cpp == 4 colour formats (and later Z24S8), nr_samples 1, last_level 0,
     2D/RECT/2D_ARRAY, not PIPE_BIND_SHARED/SCANOUT/LINEAR/front-buffer, width >= 16.
   - Everything else stays TILED/LINEAR.
2. **Layout** (`src/freedreno/fdl/fd5_layout.c`, `fdl5_layout`):
   - If `layout->ubwc`: tile_mode TILE5_3, `tile_all = true`.
   - Compute flag_pitch/flag_rows/flag_size as in section 1.
   - Set `ubwc_slices[0].offset = 0`, `ubwc_slices[0].pitch = flag_pitch`, `slices[0].offset = flag_size`.
   - `layer_size = align(flag_size + color_size, 4096)`, `ubwc_layer_size = layer_size`.
   - Then `fd_resource_offset()` returns the colour address and `fd_resource_ubwc_offset()` the flag address
     for every layer.
3. **Flag init**: tiled BOs are created FD_BO_NOMAP (`freedreno_resource.c:194`). Either:
   - create UBWC BOs mappable and memset the flag areas to 0xff after every (re)allocation (the blob's way), or
   - implement `ctx->clear_ubwc` for a5xx: a GPU fill of 0xff over [layer base, +flag_size) per layer, e.g.
     the 2D engine on an R8 linear view, followed by CCU flush and UCHE invalidate.

   The existing `needs_ubwc_clear` / `fd_batch_write_prep` hook already calls it.
4. **`fd5_gmem.c` `emit_mrt()`, sysmem branch**:
   - BUF_INFO TILE5_3 (already via `fd_resource_tile_mode`), BASE = colour.
   - `RB_MRT_FLAG_BUFFER(i)` = reloc(flag), `A5XX_RB_MRT_FLAG_BUFFER_PITCH(flag_pitch)`,
     `A5XX_RB_MRT_FLAG_BUFFER_ARRAY_PITCH(layer_size)`.
   - In the GMEM branch keep zeros, or copy the blob (sysmem flag address).
5. **`fd5_emit.h` `fd5_emit_render_cntl()`**: OR in `FLAG_MRTS(mask) | FLAG_MRTS2(mask)` for the cbufs that are
   UBWC-enabled at their level, and `FLAG_DEPTH | FLAG_DEPTH2` for a UBWC zsbuf.
   - The blob does this for binning, GMEM draws, GMEM clears and BYPASS draws.
   - The value depends on the framebuffer, so compute it from `ctx->batch->framebuffer`.
   - Leave the LRZ-clear RENDER_CNTL in fd5_draw.c as is.
6. **`emit_zs()`** (later): `RB_DEPTH_FLAG_BUFFER_BASE` = flag, `RB_DEPTH_FLAG_BUFFER_PITCH` =
   `PITCH(flag_pitch) | ARRAY_PITCH(layer_size)` (both >>6, bits 0-10 / 11-31).
7. **`emit_gmem2mem_surf()`** (GMEM only): for UBWC write RB_BLIT_FLAG_DST (flag, pitch, layer_size) and
   `RB_RESOLVE_CNTL_3 = 0xf`. Consider RB_CLEAR_CNTL bit 0 + clear colour for multi-bin passes that were
   fast-cleared (blob does it; meaning unknown).
8. **`emit_mem2gmem_surf()`**: not observed for UBWC. Until verified, avoid it:
   - force sysmem for batches that would restore a UBWC buffer, or
   - restore with a textured draw (the TP reads UBWC).
9. **`fd5_texture.c` `fd5_sampler_view_create()` / `fd5_emit.c` `emit_textures()`**: for UBWC:
   - `so->offset` = flag address of the first layer (`fd_resource_ubwc_offset`), not `fd_resource_offset`.
   - `texconst3 |= A5XX_TEX_CONST_3_FLAG | A5XX_TEX_CONST_3_TILE_ALL`.
   - ARRAY_PITCH = layer_size, PITCH = colour pitch, dwords 6-11 zero.
   - **Image/SSBO views (`fd5_image.c`) must not see UBWC**: no evidence for the image path. Exclude
     PIPE_BIND_SHADER_IMAGE from UBWC.
10. **`fd5_blitter.c`**: reject UBWC src/dst in `can_do_blit()` (falls back to the 3D blitter, which samples
    with FLAG and renders with flags). Or add the source path of section 6: RB_2D_SRC_INFO.FLAGS,
    RB_2D_SRC_FLAGS(+PITCH) and TPL1_A2D_SRC_TEXTURE_* with BASE = flag. A UBWC 2D *destination* is unknown.
11. **Transfers**:
    - Tiled resources already go through `resource_transfer_map_staging` (`freedreno_resource.c:866`). The
      staging blit must handle UBWC (point 10).
    - Keep `fd_resource_uncompress()` working for cases that need a plain layout (shared, image).
12. **Mode registers** (`fd5_emit_restore`, blitter `emit_setup`): TPL1_MODE_CNTL bit 4 as the blob
    (0x454 / 0x254 + bank field).
13. **Test plan**:
    - Compare against the sizes in section 1 (256x256, 1080x2340, 270x585).
    - Run a TP readback of a BYPASS-rendered UBWC texture.
    - Run widths that are not multiples of 16/64 (e.g. 270) and heights that are not multiples of 4/16 (585).
    - Check the LVSTAT bytes per frame.

## 9. Still uncertain

- **Hardware flag-size formula for w > 2048**: align-16-then-4K vs align-32 rows; and whether layer_size must be
  4K-aligned (it always was).
- **Other cpp values** (R8, RG8, RGB565, RGBA16F, RGBA32F), MSAA, mip levels and arrays were not captured. Block
  size per cpp is unknown on a5xx; enable cpp 4 only.
- **mem->gmem restore of a UBWC surface** (RESOLVE_CNTL_3 0x7?) and **clears in BYPASS mode** were not observed.
- **Meaning of the flag bytes**:
  - 0xff is the blob's initial value; whether 0x00 is also safe is unknown.
  - The 0x13/0x17/0x1b encoding (size classes?) is unknown.
- **RB_CLEAR_CNTL bit 0** on multi-bin resolves.
- **TPL1_MODE_CNTL bit 4**: purpose not proven.
- **The +4K leading page** of the bypass-rendered texture: allocator slack, cause not understood.
- **UBWC destination for the 2D engine** (RB_2D_DST_FLAGS) and image/SSBO access to UBWC surfaces: not exercised.
- **MDSS scanout of these buffers**: not tested. The blob's pbuffer and gralloc buffers are linear here
  (`debug.gralloc.gfx_ubwc_disable=1`).

## 10. Result on the phone (userland/mesa/freedreno-a5xx-ubwc.patch, 2026-11-29)

Default on since then (FD_A5XX_UBWC=1, FD_A5XX_UBWC_SWAP=1; `glenv=FD_A5XX_UBWC=0` turns it off). 4K kernel
run-46264080521, eight cores, same bench as series abE (docs/CORES.md):

| | home (slow) | home (fast) | Settings | late frames | render avg |
|---|---|---|---|---|---|
| abE1-3, linear | 24.4 | 35.3 | 55.2 | 1.6-2.2 % | 3.3-3.6 ms |
| ub3, ub3s2, ub3s3, UBWC | 30.2-31.0 | 41.4-42.0 | 60.0 | 0.2-0.4 % | 2.3-2.8 ms |

- ub1 (RGBA-order formats only) gave nothing (fast home 34.6): CoreAnimation's targets are BGRA.
- ub2 (BGRA too): red and blue swapped. RB writes a tiled target in R,G,B,A order whatever RB_MRT_BUF_INFO
  COLOR_SWAP says (as the 2D engine does). Fix: a tiled BGRA-class resource is sampled as its RGBA twin
  (fd5_pipe_sampler_view.texconst0_tiled, picked in emit_textures from the resource's tile mode, so an
  uncompressed resource goes back to the normal descriptor).
- Tour ubt1 (all apps, switcher, App Library, 2 rounds): colours and blur right, no hangs, GPU pool peak 81 MB
  (as before).
- No gain from FD_A5XX_TPL1_UBWC=1 (ub4: 30.6 / 42.0) or FD_A5XX_UBWC_GMEM=1 (ub5: 30.4 / 41.3): both stay off.

## 11. Dotted diagonal on home swipes (2026-12-05)

While the home screen moved, a dotted line ran from the top left corner of the screen to the bottom right one
now and then (user report, slow video). It went with FD_A5XX_UBWC=0.

Cause. CoreAnimation has no framebuffer fetch on this GPU, so its programs that need what is behind them (blend
modes, a backdrop filtered in place) bind the texture they draw into as one of their textures and read it texel
for pixel: a quad (two triangles) into the target, the target on a unit with nearest filtering. Trace seamtr3:
during a swipe the wallpaper behind the widgets is blurred at a quarter of the screen (1125x2436 -> 1082x1226 ->
288x615 -> 284x611), program 94 then filters the 284x611 texture in place, and program 30 lays it over the whole
screen, 4 times larger. In sysmem, with the target UBWC, the blocks on the quad's diagonal - the ones both
triangles reach - are written back compressed by the first triangle while the texture unit still holds their
old flags in its cache: it decodes garbage there for the second triangle. Those texels, magnified 4x with linear
filtering, were the soft dots (8x4 to 16x8 pixels) along the screen's diagonal. Linear targets are read right:
each pixel reads only its own texel, which is not written yet.
Such draws are many (run lq: 12908 in 200 s; targets 1125x300, 480x640, 1082x1226, 284x611, 288x615, strips
7x-9x x 1794, and now and then the 1125x2436 canvas itself on the lock screen), all of them quads.

Fix: freedreno-a5xx-ubwcloop.patch (fd_draw_vbo). A quad into a UBWC colour buffer that its fragment program
reads (a texture the program uses - shader_info.textures_used - not one merely left bound by an earlier
program) is drawn as two draws of one triangle, with the texture barrier of freedreno-texbarrier.patch before
each (colour cache written back, caches dropped, nothing leaves the batch). Any other draw of that kind takes
the target off UBWC for good first (none seen). FD_A5XX_UBWC_LOOP=0: off, 3: linear always, 2: a line for each.

Results (kernel run-47397565323, 25 small drags with the detector below holding each frame with the line, then
bench.py slow / fast home):

| userland | rule | frames held with the line | slow home | fast home |
|---|---|---|---|---|
| 47454977665 | none (the line) | 25-26 | 54.1-54.3 | 56.9-57.1 |
| 47494218095 | uploaded + drawn into goes linear (first fix, removed) | 0 | 41.5-42.9 | 52.0 |
| 47514954024 | target read by its own draw goes linear | 0 | 48.0-49.4 | 52.4-55.9 |
| 47518062618 | such a quad as two draws with barriers (kept) | 0 | 53.2 | 56.7 |

The first fix (freedreno-a5xx-ubwcupload.patch: an uploaded texture bound as a colour buffer goes linear) hid
the line by taking every offscreen target of CoreAnimation off UBWC (eagl uploads zeros into a fresh texture,
so all of them counted as uploaded), the canvases included: -12 fps. Going linear only for targets that are
read by their own draw still lost the canvas, which the lock screen reads once, for the rest of the session.
Not the cause, tried on the way (LEFTOVERS.md): the blob's CCU offset and end of a BYPASS pass, size limits,
no blending into compressed targets, blits as two draws, one SP core, RB_MRT_BUF_INFO 0x1000; and, before UBWC
was known to be it, the copy of a frame to its scanout surface (one triangle, detach, surfaces another display
surface names) and a present lock in the kernel. The detector (eagl patch_seamcheck.py, glseam=1/2: read each
shown frame along the wallpaper quad's diagonal, hold a frame with the line 3 s) met the screen's diagonal only
near the middle; removed with those tries (2026-12-05: with all of them off, 0 frames with the line and the same
fps: slow home 59.2 / 58.2 in the seconds the GPU is busy against 57.7 / 58.8).
