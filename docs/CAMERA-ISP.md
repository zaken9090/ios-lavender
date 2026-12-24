# The camera through the SoC's own blocks

iOS's camera stack talks to an Apple ISP. The port answers it with the SoC's blocks; each has a boot-arg to go back to the CPU.

| Step | Block | Patch | Off |
|---|---|---|---|
| Raw frame for the statistics (exposure, white balance) | VFE0, RDI output | camera patches before 1510 | - |
| Raw to 4:2:0: black level, demosaic, colour matrix, gamma, scaling | VFE0, pixel path | 1512 | `lv_vfe_pix=0` |
| Noise reduction | CPP | 1514 | `lv_cpp=0` |
| Live Photo JPEGs | JPEG encoder | 1510, 1513 | `lv_jpeg_hw=0` |
| Photo, dim light, burst, front camera | CPU (NEON) at the sensor's size, CPP, CPU enlarges | 1515 | `lv_cpp_still=0` |
| Photo, good light, back camera | sensor at 4000x3000 for one frame, VFE1 out of memory, CPP in four tiles | 1516, 1544 | `lv_shot=0`; `lv_vfe_still=0`: by the CPU |
| HDR photo | five frames at 4000x3000, other exposures, CPU (NEON); iOS fuses them on the GPU (METAL-PLAN.md, 2026-12-19) | 1517 | `lv_isp_hdr=0` |

A frame: sensor -> CSID -> VFE0 -> one of three buffers -> CPP -> the iOS surface. The CPU reads the raw frame and the
luma for the statistics while the CPP works, and copies nothing unless the picture must be turned (front camera),
enlarged (back camera's video, 2000 -> 2304 wide) or is wanted twice.

Lens shading, hot pixels, local tones and sharpening came with 1522-1536 (below): in the blocks for previews and video, in the raw
conversion for photos, the sharpening in the CPP for both. Still on the CPU: the statistics, photos from raw, the quarter turn of the
video preview.

Photos while recording: iOS's own noise reduction keeps its pyramids in small two-plane surfaces and looks at one plane in three
formats. The GPU takes such surfaces in place (xnu 1537, `lv_surf_planes=0`: copies, with vertical stripes in the photo).

## CPP (xnu 1514)

A filter and scaler from memory to memory, run by a microcontroller.

- **Firmware**: from the phone's vendor partition (`firmware/cpp_firmware_v1_12_0.fw` for core 0x60010002), read at the
  first frame, pushed through a FIFO, 6 ms. Another core version's firmware also starts, and never answers a frame.
- **Power domain**: after the load the domain must go into hardware control, because the firmware switches the core between
  frames. Left on by software, the microcontroller hung at a random 1 frame in 5 to 12, whatever the clock, the message or the pauses.
  With it: 1500 of 1500. Its core registers do not answer without power: software control first, then read them.
- **Clock**: 300 MHz (the VFE's source and level). A 1080p frame takes 10 ms (11.5 at 240 MHz).
- **Above 30 frames/s** (slo-mo) the CPP works on a frame while the CPU copies the one before from the other of two
  buffers; one after the other took 19 ms and gave 53 frames/s. The buffers are taken at the first frame, while the GPU pool
  has room: later it is full, and the frames silently went without the noise reduction ("through the CPP" in the log counts).
- **Memory**: stream 0xa00 on the Venus context bank (1:1 below 3 GB), one SMR. The output surface's lines are dropped from
  the caches before the start, else old lines land on the new picture.
- **Message**: one a frame, 790 words + 63 a stripe. All tables may be zero but three 80-word blocks (Y, Cb, Cr). A stripe is at
  most 360 pixels of output and reads 26 (luma) or 22 (chroma) more on each inner side.
- **Noise reduction**: four wavelet scales. Per scale: 1/width (a detail smaller than the width goes, softly), a cut-off and
  a weight 0..16. Weight 0 gives the input bit for bit. The widths follow the square root of sensor gain x digital gain;
  `lv_cpp_y` / `lv_cpp_c` are the widths at gain 1x in 1/16 levels (12 / 14), `lv_cpp_wy` / `lv_cpp_wc` the weights (16).
- **A failure** (no answer in 100 ms) uses the frame as it is and starts the block anew; after five it stays off until the next boot.

Measured (Photo preview, gain 8x): luma noise 2.3 -> 1.0-1.7 levels with edges kept (24 -> 23), chroma 1.7 -> 0.3.
Power +0.03-0.05 W, CPU +5-10 % of a core. Photo and Video stay at 30 frames/s, the slo-mo preview at 60. While slo-mo records,
about 58 (60 without the CPP); the dip in the first second of a recording is there without it too.

## Photos (xnu 1515-1517)

* 12 megapixels: the preview's sensor mode is 2000x1500. For a photo the camera thread stops the stream, writes the 4000x3000
  table, takes the frame through the RDI output, goes back. Same data lanes, same clocks; the preview stands for about 0.6 s.
  The exposure carries over in lines (both modes 30 frames/s); measured brightness differs by 1 %.
* The raw frame's 15,000,000 bytes lie in the 16 MB between the GPU pool and iOS's RAM. The pool takes whole 64 MB chunks, so
  this stays free as long as dram-base is 16 MB above a chunk's end; `sh_pa()` checks it and the photo falls back otherwise.
* One frame out of a running stream: the write master's frame pattern, changed at a start of frame. Frame done also came for a
  frame that was not written, so a marker in the buffer's last bytes decides.
* HDR: command 0x222 = number of frames and their exposures. One buffer more than that is queued: the metered frame goes first,
  marked "prebracket". Marks in the AE section of the frame's metadata (see `mk_isphdr.py`). A command left unanswered loses the
  photo without any error on the screen.

## Video and Slo-mo preview (xnu 1518-1521)

- GPU pool 288 MB in chunks of 32 MB (dram-base 0xB4000000; the 12 megapixel frame uses the 16 MB below it). With 256 MB the
  Video preview found no room for its pictures after an HDR photo and a burst.
- Statistics above 30 frames/s come from every second frame, and only the raw lines they read are taken out of the caches.
- VideoToolbox asks the scaler for a packed 10-bit P3 preview. The display shows the scaler's 8-bit picture instead, so that
  picture stays BT.709 (the MDP's matrix does the colours) and the packed copy is written only while the display holds none of
  the 8-bit pictures (`lv_m2s_lazy=0`: always). Recording Slo-mo went from 380 % of a core to 230-270 %.
- A frame's time must be even and in the past. CMCapture leaves a preview frame out when it is stamped less than about 15.8 ms
  after the last one (60 frames/s). Stamps of the moment a picture was ready shook by some ms and cost every third frame; a
  frame now carries the time of the ISP's tick (`lv_isp_stamp=1`: the moment it is ready).

Measured on 2026-12-19 (charger off): Photo preview 3.15 W; with the torch on, Video 4.0-4.1 W and Slo-mo 4.4-4.5 W, the hottest
sensor 68 C. Preview and file: 30 and 60 frames/s.

## Picture quality (xnu 1522-1532)

- Lens shading: the module's memory (bus 1, 0x51 rear, 0x50 front) holds what each colour saw of an even grey at 17 x 13 places.
  The gain is the highest of them over the local one. Previews use VFE0's mesh (two banks, the idle one is written and flipped at a
  start of frame); photos the same gains on the CPU. `lv_lsc=70`: percent of the full correction, `lv_lsc_dim=40` from 32x gain on.
- The same memory names the module's maker, and that maker's colour matrices are taken.
- Focus: a scene with far less detail than the last one is accepted after one scan.
- White balance: with almost no light from the mean of the whole picture, not from the few samples noise lifts above black.
- Sharpness: the CPP's detail block with a kernel of our own (sample minus a Gaussian). `lv_sharp=100`; none from 64x gain.
- Local tones: shadows up and lights down through the shading mesh. `lv_ltm=100`; none from 32x gain.
- The hardware's gamma curve meets its linear foot without a step.
- Hot pixels: VFE0's defect block for previews, a look at both neighbours of the colour for photos from 8x gain (`lv_hotpix`).
- The preview stands 0.16 s plus the exposures for a 12 megapixel photo, not 0.47: sensor tables at 400 kHz, the sensor stopped
  before the pixel path.
- The CX rail keeps its level with the display off as long as the camera's blocks run on it: lowering it hung the phone. The same holds for the
  DRAM clock (xnu 1540, `mk_camddr.py`): at 200 MHz a still running camera overflowed, a frame took 78 ms, and the phone hung.

## One SMMU bank for Venus, JPEG and the raw outputs (xnu 1533)

A recorded translation fault makes the bank drop every later access unless SCTLR.HUPCF is set. One failed write of Venus therefore
stopped the JPEG block, the 12 megapixel frames and Venus' firmware until the next boot. HUPCF is set now, and the message pump logs
and clears a fault.

The fault itself was ours (xnu 1534). A new address of a write master acts only from the second start of frame after the register
update, so the first 12 megapixel frame of every photo went into the 4 MB preview buffer and over what lies behind it, sometimes the
bank's own page tables. The reload command (0x080) makes the address act at once. That frame counted as lost before; a photo is a
frame (130 ms) quicker now. Checked: 16 HDR photos in a row, no frame lost, no byte changed behind the buffer.

## Ten bits, not eight (xnu 1536)

Bits 13:12 of 0x088 say how wide the raw samples are. At the reset value the pixel path sees 8 bits: steps of four raw counts, and
in the darkest parts green passes the first step before red and blue do, which gave green rings. The value is 1 now (10 bits).

## The AE matrix (xnu 1535)

iOS switches it on with command 0x820b and expects 16 x 16 levels of 16 bits in the AE section (+0x250 width, +0x251 height, +0x252
valid, +0x254 data). It compares their row and column sums to see whether the scene stands still. Without the matrix it scaled the
picture down and summed pixels on the CPU: mediaserverd 115 -> 93 % of a core in Photo.

## Rules of the VFE's pixel path (xnu 1512)

- It starts after two raw frames of the session; started earlier the raw output gives none.
- No table writes while pixels flow: digital gain is in the colour matrix, which changes between frames.
- The scaler only makes smaller and must take every line; the last line written is garbage (4 lines more than used).
- Only outputs with a write master behind them may be enabled.

## The planes' borders (xnu 1538-1539)

Front photos showed a short green line at the picture's edge in the viewer (5 to 12 of 16). The photo files were right. The viewer
plays the Live Photo movie when a photo comes up and keeps its last frame on the screen, and the movie had the line:

- The VFE's luma writer goes 128 bytes past its plane's end. The chroma plane began right there: its first 64 pairs were always
  the same foreign value.
- The front camera's frame is turned by 180 degrees into iOS's surface, so these pairs were the last ones of the last row, and the
  movie's stabiliser brought them into view.

xnu 1539 (`mk_vfegap.py`, `lv_vfe_gap=0`: as before) begins the chroma plane 4 KB after the luma's end: 0 of 16 photos have the line.

xnu 1538 (`mk_m2sinplace.py`, `lv_m2s_inplace=0`) was found on the way: the scaler draws into ordinary surfaces in place instead of
copying the whole surface to a buffer and back for every tile of a photo (12.7 ms -> 3.9 ms a tile).

Known and left: the stabiliser's kernel that repeats the last rows into the padding below the picture leaves every second pair of
them zero. The encoder gets the picture without the padding, so nothing of it is seen.

## Time-lapse frames (xnu 1541)

A time-lapse is made of stills of 4224 x 2376. The enlargement after the noise reduction stopped at 4096 pixels a row and refused; the
log said "to 4224x2376 ...: FAILED", iOS got the buffer untouched, and the movie showed coloured stripes. The limit is 4608 now
(`mk_wide.py`). A still that cannot be made shows up in the log only: look for "FAILED" after a change of sizes.

## Greys without a tint (xnu 1542)

Previews, videos and the Live Photo movie were greener than the photo of the same scene: green 3 to 6 of 255 above red and blue. With
the CPU's conversion (`lv_vfe_pix=0`) the difference was 0.8, without the CPP it stayed. The block's output fitted to its own RGB planes
showed why:

- Chroma is a x (d + k x e): the second weight is relative to the first. The registers held the product, so the second colour
  difference counted half.
- The block drops the fraction: greys came out at 127.4 and 127.3. One of the two offsets is 129 now (both: too pink).
- The colour matrix has steps of 1/128; its rows' sums differed by up to 1 % after rounding. The diagonal takes the rest now.

`mk_vfetint.py`, `lv_vfe_tint=0`: as before. Against the CPU's conversion of the same scene red and blue
are within 1 level of green at all tones but the blackest (2). The framebuffer's own 4:2:0
conversion (screenshots, pictures the CPU composes) rounds now too; it was one level greener.

## Dark tones in dim light (xnu 1543)

At 8x of gain and more the dark tones of previews, videos and the Live Photo movie were purple: noise cannot go below black, the
colour matrix spreads it and is cut off at zero again, and the white balance has doubled red and blue. The hardware has no block
known for this (the stock system leaves the chroma suppression off), so the CPU fades chroma by the luma before the noise reduction:
nothing below a sixth of a limit, all from the limit on, 32 of 255 at 8x to 96 from 32x on. `mk_darkfade.py`, `lv_vfe_fade=100`
(percent of the limit, 0: off).

Measured on a black surface in a dim room (red and blue above green, of 255): photo preview +10/+6 -> +4/+2, video +5/+8 -> +1/+3,
Slo-mo +12/+11 -> +3/+2, the same in the files. In good light nothing runs and nothing changes. It takes 2 ms a frame at 1504x1128 and
3.4 at 1920x1080; Slo-mo's frame 12.7 instead of 9.1 ms, still 60 frames/s.

On the band threads (xnu 1607): the fade ran on the frame tick's thread, a Gold core. Once iOS has cut the Gold cores to 1113 MHz
for the heat (made on the desk with `lv:tempfake 10`), Slo-mo's tick took 15.4 of its 16.6 ms in dim light and pictures were shown
twice, 22 times in 17 s: the user's "the picture trembles" in Slo-mo on a warm phone in the evening. The hardware made the picture,
so the conversion's four Silver band threads have nothing to do: the fade's row pairs are shared out among them and the tick's thread
by the conversion's weights, each band taking its rows out of the caches and writing them out. The fade 3.4 -> 1.4-1.6 ms a frame at
1920x1080; Slo-mo's tick 12.9 -> 10.3 ms at 1747 MHz and 15.4 -> 13.3 at 1113; pictures shown twice at 1113 MHz: 6 in 21 s.
`mk_darkfadepar.py`, `lv_vfe_fade_par=0`: as before. Still slow at 1113 MHz is the zoom drag itself (22-38 pictures a second for
its 2-3 s, 48-61 at full speed). Measured 2026-12-24 (runs q24b1-q24b4): it is not the camera. iOS zooms the preview in the
scaler's transfer, which then filters two megapixels a frame on five threads (8.3-9.3 ms a transfer at 1113 MHz against 6.6
unzoomed; 7.2 against 4.4 at full speed), and the scaler still makes 57-60 transfers a second through the whole drag; held at a
zoom the screen shows 58-61 pictures a second, capped or not. During the drag the window server composes the zoom dial's frames
(68-71 draws and 4 clears each, the camera's layer stays on its plane) and its render thread fills a core: 98 % at 1113 MHz,
about 30 ms a frame. Its profile (`sweetprof=backboardd`, 12199 user samples): CoreAnimation 33 % (the layer tree prepared anew
each frame: Updater::prepare_layer0 / prepare_layer / layer_node, LayerNode::delete_node, the hit-test tree; shapes scan-converted
on the CPU), Mesa 10 %, our GL layer 4 %, the rest the 125 touch reports a second on their way through backboardd, and a quarter
of all samples in the kernel. Stock code on a clock the heat has halved: the lever is the camera's own heat, not this path. Where
the band threads are busy
themselves (Portrait's second camera, the panorama pipe) the fade waits for them: 4.0-4.7 ms a frame, 5.2-5.6 before.

## Photos by the second VFE (xnu 1544)

All photos (12 megapixels, the HDR series, dim light, the front camera, a photo while recording) are made from their raw frame by VFE1,
with the preview's black level, shading, demosaic, colours and tones. `mk_vfefetch.py`, `lv_vfe_still=0`: by the CPU.

- Not live: the 4000x3000 mode sends a line in 10.42 us, VFE0's pixel path at 300 MHz needs 13.3: a CAMIF error on every frame. VFE1 is
  idle and its bus can read a stored raw frame (the fetch engine), so the sensor's speed does not matter. 12 megapixels take 53 ms,
  2000x1500 15 ms. Done = the interrupt bits of both write masters.
- VFE1 is reset once, at its first use, and its clocks and power stay on after that (19 MHz between photos). A reset after each run,
  halted before or not, made it hang at the 11th photo; power or clocks off and on again without a reset, at the next one. A write to
  a hung VFE1 is a bus error and a panic, so after one timeout it is left alone and the CPU makes the photos.
- The demosaic keeps the last 8 lines and the last one written is not good: 12 lines less, the width in proportion, then enlarged.
- iOS's photo surfaces are not contiguous. The picture goes into 18 MB of the GPU pool that are taken for this photo only; no room: the CPU.
- The frames of the HDR series go through the CPP too; without it their colour noise at 2x of gain was four times the CPU path's.

Measured at 2.1x of gain, in iOS's finished HDR photo (CPU path -> VFE1): colour noise on paper 0.65 -> 0.14, detail (mean Laplacian) 7.7 -> 12.5,
grain in luma 1.6 -> 2.8, lit area 191 -> 215 (the preview shows 210). The series of five takes 0.93 s instead of 0.77.
VFE1 left on costs nothing measurable with the screen off (100 s on battery, one boot, the camera used before both): median 850 mW before the
first photo and 850 after it; with `lv_panel_sleep=3` 581 and 582. Portrait: both cameras by VFE1.

## Portrait: depth from the two back cameras (2026-12-20, in work)

Portrait takes a picture, but its background stays sharp. Not a shader: all the functions asked for are in the cache. CMCapture runs the
mode on the one wide camera (`SRC:Wide back`) and the preview's sink says `depth:0`: there is no depth source. An iPhone X takes it from
the stereo pair at the back. iOS has the rest: the stereo matching of photos (Metal), the matte, the renderer.

The second camera (xnu 1549, `lv:cam2 1|0`, `lv:cam2 e LINES GAIN`): S5K5E8, bus 0, 0x18, 1296x972 RAW10 at 30 frames/s. Two lanes into
CSIPHY0, CSID0, ISPIF RDI1, VFE0's RDI1, write master 1; the main camera keeps its own path. The sensor's tables are read at run time
from the vendor's library. All the CCI traffic stays in the main camera's live thread. It exposes by itself (green's mean).
Seen on the phone: 254 frames in 8.5 s beside the main camera's 30 frames/s, no overflow.

The pair: the main's 2000x1500 is 0.5413 of its size in the second's 1296x972, turned by 0.13 degrees, 83 % of its field.

The telephoto channel (xnu 1550, `lv_cam_tele=1`, off by default): iOS joins channel 0 (wide) and channel 1 (telephoto) in its dual
camera. Channel 1 is the middle half of the main camera's picture, what the user sees in Portrait; channel 0 then is the second camera's
(xnu 1553, `lv_cam_duo`), only there to measure the depth. The pair's calibration is answered by command 0x7002 (xnu 1552).
The ISP's platform number decides which modules H10ISP looks for. Ours had a rear and a front one only; with it iOS refuses the whole
camera as soon as a telephoto shows up. With `lv_cam_tele=1` the kernel answers 0xa1: rear, rear telephoto, front, no infrared.

While both channels run, H10ISP holds a frame until its partner is there (`H10ISPGraphFrameSyncNode`). It finds partners by a word in
section 0 of the metadata, +0x1f8: bit 31 valid, four bits how many belong together, 24 bits the tick's number. Without it the preview
stays black. Section 0's +0x1ca names the channel. Portrait's photo is command 0x247: the layout of 0x222, sent to the telephoto alone,
but each still is expected of both channels, again with one tag.

After a run of both cameras the ISPIF must be reset with CSID0's clocks on (its RDI1 takes them), and RDI1 is switched off before the
second sensor stops. Otherwise the reset never ends and the main camera gives no frames.

With the telephoto present iOS prepares Portrait's renderer at mediaserverd's start: 86-104 MB, over its limit of 75 (xnu 1551).

mediaserverd's memory limits (xnu 1593, 2026-12-23). iOS gives it 1600 MB while it counts as active and 75 MB (135 here) when
idle, and on this phone the two change in bursts that have nothing to do with the camera (66 times at an unlock, for the
wallpaper's movie), or not at all in a boot - so the camera often ran under the idle limit. Its footprint, with the GPU
driver's buffers in the process: Photo 295 MB, Portrait 345, Photo after Portrait 362, Video 126-168, iOS's preparation of the
effects after a boot 479 MB for half a minute; before and after the camera 52-67 MB (Mesa's buffer cache, METAL-PLAN). Every
test and every build checked by hand had `lv_msd_extra=300` on its command line, which hid it: in a plain boot mediaserverd
was killed at the unlock or with the camera on (2 of 2 tours with the rule off, footprint 308-311 MB against 135). Now, over
the idle limit, it gets the active one while a camera streams or it gave the GPU work in the last 10 s (`lv_msd_busy=0`: as
before): 2 of 2 tours without a kill, no `lv_msd_extra`.

The live depth (xnu 1554, `lv_cam_depth`): iOS asks the ISP for the buffer pools of its depth engine (command 0x116) and expects one more
surface in a frame's completion, plus the scale and the offset of its values in the frame's metadata. The kernel computes the map: both
pictures at 320x240, block matching of their gradients over 40 shifts in NEON on a thread of its own, unsure places marked invalid;
iOS fills and filters it along the picture. `lv_cam_dfake=1` sends a round foreground instead, `lv_cam_dx` / `lv_cam_dy` (512 = 0) move
the second picture.

The renderer's shaders (five of iOS's libraries, 179 kernels) came into the local cache on 2026-12-20. Two are left out: one step of the
photo depth filter (a buffer Iridium cannot type) and the colour cubes of the lighting effects.

## The ISPIF's commands (xnu 1564)

Portrait went black or stood still from its second use on (the first use after a boot worked): the main camera gave no start of
frame while the second one streamed, iOS timed out on the stream every 2 s and started it again. The ISPIF's interface command
register (0x248) has two bits an interface: PIX0 at bit 0, RDI0 at 8, RDI1 at 24; 0 = off at the frame boundary, 1 = on at the frame
boundary, 3 = leave it. An "on" waits there for the interface's next frame. Each write put 3 into the other fields and so took back a
command that still waited: the second camera's "RDI1 on" right after the main camera's "RDI0 on", and the pixel path's "PIX0 on" right
after "RDI1 on". The second camera's first start was slow (its tables from the vendor partition, its buffers) and came after those
frames. Now the register is written like the stock driver does it: a copy of all commands given since the ISPIF's reset.
Check: Photo -> Portrait three times: no "Frame Receive Timeout", both cameras give frames each time.

## Widths not of 16s (xnu 1565)

With the telephoto channel on (`lv_cam_tele=1`, needed for Portrait) iOS asks the back camera's picture at 1656 x 1240. The pixel
path's scaler writes multiples of 16 only, so each such frame went by the CPU in five bands, without the noise reduction. Now the
pixel path makes 1664 when the surface's rows have room for it (their bytes a line are 1664); the last columns land in the padding,
and the window on the sensor grows by as much so the picture keeps its shape. Photo with the telephoto on: hardware ISP 418 of 421
frames (was 0), through the CPP; all processes 428 -> 387 % CPU. `lv_vfe_w16=0`: as before.
Left with the telephoto on (sweetprof on kernel_task, 30 s of Photo): the telephoto's picture enlarged from the middle half of the
back camera's (lv_neon_fit_part, two surfaces a frame) and a quarter-turn path; together ~1.8 cores more than without it.

## Smoothness and mode switches (xnu 1566-1573, 2026-12-21)

From the user's report (jerks in Photo and Square, a shake in Slo-mo at a normal frame rate, stripes at a mode switch, a slow
switch between the back and the front camera, Portrait at 18 frames a second):
- **The tick follows the sensor (1569).** The tick that hands a picture to iOS ran on its own timer and took the VFE's latest
  frame; the two clocks drift, so now and then a frame went out twice and the next one was skipped. Slo-mo, timer: 38 frames
  twice and 39 skipped in 300; Photo 11 twice. Now the next tick is set a little after the next frame is due (the last frame's
  time + a period + `lv_isp_lock_us`, 2000), at once when a frame waits, on the timer when the sensor is late: 0 and 0 in every
  mode. `lv_isp_lock=0`: the timer alone.
  **This made the screen worse until 1575:** the ticks, and so the frames' time stamps, were no longer even, and CMCapture drops
  a preview frame stamped less than ~15.8 ms after the one before: Slo-mo on the screen fell from 60.0 to 45-47 frames a second.
  1575 keeps the timer's even period and moves its phase towards the sensor by at most `lv_isp_slew_us` (100) a tick:
  | Slo-mo | on the screen | longest gap | sensor frames twice / skipped in 300 |
  |---|---|---|---|
  | timer (before 1569) | 60.0 | 26 ms | up to 38 / 39 |
  | 1569 | 45-47 | 52 ms | 0 / 0 |
  | 1575 | 60.0 | 19 ms | 0 / 0 |
- **Black, not the test pattern (1566).** Before a mode's first frame the ISP drew its moving test bands; now a black picture
  (iOS shows its blur over it). `lv_isp_pattern=1`: the bands.
- **The raw buffer's check (1571).** Each camera stop read the whole raw buffer (4 MB, not cached) a byte at a time; now one byte
  in 64. Front camera path 461 -> 132 ms, its first frame 800 -> 466 ms after the start.
- **Portrait's frames at 30 from the ISP (1572, 1573); on the screen still 7-8** once iOS draws the blur: the GPU is then ~78 %
  busy at 647 MHz with it, whatever the ISP gives (the 50 a second of the first ten seconds is the interface moving). Open. The tick did the back camera's picture (13 ms), the telephoto's (9), the depth feed (19) and the
  second camera's colour picture (12) one after another. The colour picture is made on its own thread meanwhile (`lv_duo_par=0`:
  in line), from a cached map of the raw buffer (`lv_duo_cache=0`: the uncached one; 12 -> 3 ms), and the depth feed's shrink
  copies a line at a time into a cached line (19 -> 5 ms). 18.4 -> 30.0 frames a second.
- Lines for this: `LV CAM: start: lib, power, sensor tables, module data, path` (1567), `LV ISP: tick (300 frames): main,
  second, duo ... sensor frames taken twice, skipped` (1568, 1569) and `LV ISP: tick steps:` (1570).

## Panorama in a pipeline (xnu 1574)

Panorama streams 4032x3024 pictures (pool 1) by the still route every frame, beside the preview's picture (pool 4): A, VFE1
develops the raw frame and the darks are faded (26 ms); B, the CPP's noise reduction and the enlargement (26-37 ms); then the
preview (15 ms). One after another that was 14 frames a second. Now A of this frame and B of the frame before each run on a
thread of their own while the tick makes the preview; B takes the CPP first and the preview's job follows; the tick waits for B
before it sends the frame, the next tick for A. The picture in pool 1 is one frame late (the first one is given twice). Own
buffers (two developed pictures, one CPP output, 15 MB of the GPU pool). Once the pipeline has run, the CPP and the band threads
each have a lock (one job at a time). 14 -> 25 frames a second. `lv_pano_pipe=0`: in line. Line: `LV ISP: pano pipe (60 frames)`.

### Panorama in dim light (xnu 1611, 1612)

The user's check of 2026-12-24: "in a dark room the preview tears a little in Panorama". Two things, both only where the dark
tones' fade is at work (gain from 8x):
- **The tick ran over its frame (1611).** B's enlargement to 4032x3024 gave its rows to the band threads in equal parts: one Gold
  band (the caller's) and four Silver ones, 2.7 against 7.3 ms a fifth, so the whole took a Silver fifth's time, and longer when
  the preview's fade (a band job too) came in between: B 31-34 ms, the tick 33.4-34.7 ms of its 33.3, 16-21 of 300 sensor frames
  lost (run q24f2; the manual run had 16-20). Now the rows go by weight as the conversion's and the fade's do, a Gold band 100, a
  Silver one `lv_fit_ewt` (37: 5.2 against 5.6 ms a band; 0: equal parts). Enlargement 13-16 -> 9 ms, the tick 29.5 ms, 0-1 of
  300 frames lost (runs q24f5-q24f7); a 12 MP still's enlargement 6 ms.
- **A band job's description had no owner (1612).** The tick (fade, flushes) and B (enlargement, its flush) each wrote their job
  into the shared description before taking the band threads' lock and took their mark back after giving it. A band thread that
  woke late for the enlargement could find the tick's next job there and leave its rows of the 12 MP picture as they were two
  frames before; the Camera application makes Panorama's preview out of these pictures. The lock is now taken first; the
  enlargement's tables and row buffers belong to its holder too. Found by reading. The user's next check (the same day, both
  patches in) still saw vertical tears in Panorama's preview: this was not their cause, or not all of it. Kept: the description
  did lack an owner.
Line: `LV ISP: pano pipe: enlargement by band ... us`.

## Taking a panorama (2026-12-21)

Panorama showed a preview but never saved a picture, and its preview stayed blurred for 3-6 s. Two causes, both on our side:
- The Camera app makes its panorama processor only when MobileGestalt says "PanoramaCameraCapability"; that is `/product/camera`
  `panorama` = 1 of the device tree, which ours lacked. The creation returned -1; the app then waited for the processor's picture
  queue until a timeout (the blur) and had nothing to take a panorama with. `tools/adtflash.py` now sets it beside `flash`. After
  the change one boot needs `lv_mgreset=1` (MobileGestalt caches the answers).
- The panorama's noise reduction runs with Metal inside the Camera app. Without a device its output is empty, nobody checks it, and
  the app died in a copy from address 0 at the shutter ("Lock Failure"). LVMetal's default process list now has `Camera`. Its
  shaders were in the cache already (the same noise reduction as mediaserverd's).

The two belong together: the device tree's answer without the Metal device makes the app crash at the shutter.
Checked on the bench: a panorama started and stopped with the phone still is saved, its thumbnail is right; all modes toured with
Metal in the app: no timeouts, no crash, Portrait 30 frames a second; Panorama 23 (25 before its processor worked).
Not checked: a real sweep (the phone has to be moved by hand); colour noise in the preview's dark corner during the take.

**Measure what is seen.** The ISP's `tick` lines say how many frames iOS gets, not how many reach the panel. A change here counts
only with the SWEET FPS lines (frames and the longest gap) of the same seconds; both mistakes above came from the tick lines alone.

The mode dial (xnu 1594 + userland/camera/lvcamui.m, 2026-12-24). iOS 16's Camera changes one mode a swipe: its dial is a
control without a pan (a tap picks the label under the finger), and the viewfinder controller's two swipe recognisers go to
the next or the previous mode wherever the finger went - a drag of 600 px across the dial moved one label. With a mode change
of 1-2 s here, crossing the dial took a swipe and a wait for every mode; later iOS versions scroll the strip. Now a pan
recogniser on the dial moves the strip of labels with the finger, shows the label in the middle as chosen, and on release
selects it the way the dial's own tap does (`-setSelectedMode:animated:` and the value-changed action): one mode change for
the whole way. The swipes that start on the dial wait for the pan to fail; a swipe on the picture is one mode as before, a
tap on a label as before. The library is `liblv-camui.dylib`; the kernel installs it from the payload and starts Camera with
it inserted (`kern.exec_inject`), only when the payload brings it. `lv_cam_dial=0`: not inserted. Checked: a drag of 800 px
Photo -> Pano (the end), 900 px back Pano -> Video, a slow 240 px one label, a fast 750 px Photo -> Time-lapse (the other
end), each with one camera start; the camera regression as before. (The strip's range is worked out from the labels: the
dial's `-_horizontalContainerCenterForMode:` answers for the selected label whatever mode it is asked for.)

Slo-mo restarting every 4.7 s (xnu 1595 + 1596, 2026-12-24). Seen by hand: "heavy lag" in Slo-mo that never ended. In the
log the camera ran 2.1 s, stopped, was closed 2.3 s later and opened again, 83 times in a row without a touch; in
mediaserverd the stack of that moment is CMCapture's handler of "Frame Receive Timeout", which invalidates the device. The
kernel had sent 3-4 frames in those 2 s with buffers still queued, or all nine with none coming back, and one conversion
call in the log had taken 37 s. Cause: since Panorama's pipeline the CPP has one user at a time, kept by a mutex whose
owner was a thread. At 60 frames/s the frame tick begins a frame's noise reduction and the next tick ends it; a tick that
is late arms the next one at once, and the thread-call pool runs that one on another thread before the first is back in
the pool. Its end did not give the CPP back (not the owner) and its begin slept for the owner without a limit, with a pair
of buffers taken and the chain of ticks ended. After iOS's timeout the next start's tick ran on the owner's thread and its
give woke the sleeper, which went on with a frame of the stream before - next to the new chain, in code written for one
thread. Needs Panorama's pipeline to have run once in the boot; iOS's own preparation after a boot does that, the mode
tours that reach Slo-mo before Panorama do not, so the tours were clean.
1596: the owner is "the tick" on whatever thread it works (`lv_cpp_owner=0`: a thread, as before). 1595: one frame tick at
a time - a tick that meets one at work leaves and the one at work arms the next; a stop first lets the tick at work end
(300 ms at most) and holds new ones off before the sensor goes (`lv_isp_solo=0`: as before); ticks over 250 ms and ticks
that met one at work are logged. Check with a test kernel that makes every 4th tick late (branch diag-late,
`lv_isp_late=4`), Panorama then Slo-mo: old rules 6 restarts in 70 s and ticks of 40-127 ms, new rules none; the kernel
without the test patch: Slo-mo 41 s + 30 s after Panorama at 60.0, capture run and mode tour as before. The summaries'
"timeouts 0" reads mediaserverd's stderr and saw none of this without `sweetstderr=mediaserverd`: count the kernel's own
lines instead (stopped, closed 2.3 s later, opened, started).

## The manual check of 2026-12-23 (xnu 1598-1603)

From the user's report on the kernel with 1597 (the picture trembles in Slo-mo after zooming in and out, a first frame
"with artifacts" at a mode switch, Panorama's preview tearing, the lens heard as before):
- **Camera commands are not all logged (1598).** The driver logged every command of iOS and every focus window; a zoom
  gesture sends some 550 a second (25 thousand of the 67 thousand lines of a 15 minute session). Four lines a second for
  a command kind now, the rest counted (`lv_isp_cmdlog=1`: all). Measured with three zoom drags in Slo-mo: 757 -> 39 log
  lines a second during a drag; the pictures a second on the screen are the same with a cool phone (49 for the first
  second of a drag, then 59-61), so the log was a cost, not the cause of the trembling, which the user saw with the
  Gold cores capped by iOS's thermal control.
- **Focus is kept when nothing changed (1599).** iOS asks for focus at every camera start, and the climb moved the lens
  three or four times in 32-code jumps to end where it began (97 runs in the session, 90 asked by iOS, the end a median
  27 codes from the start): the ticks the user hears. A request that comes within `lv_af_keep_fr` (60) frames after a
  start, with the lens on the last lock's code, the sharpness within `lv_af_keep` (15 %, twice that upwards) of the
  lock's and the brightness within 25, is answered without a move ("AF kept at code N"). Measured: 3 of 3 starts kept
  in one run, 7 of 12 in a tour over all modes and both cameras (3 climbs, 2 starts without a request).
  `lv_af_keep=0`: always climb. A try, off by default: `lv_af_glide=N` moves the lens in steps of N codes.
- **The hardware preview's ring has four buffers (1600).** The VFE's next target was chosen among three buffers and only
  the one being written and the one held by a reader were spared: the newest whole frame could become the next target
  before the tick had taken it, and a tick that read late (Panorama at 1x, where the preview's CPP job waits for the
  12 MP one; Slo-mo with a capped CPU) read a buffer the sensor was writing again. Four buffers, the newest spared too
  (`lv_vfe_nb=3`: as before).
- **A packed surface names its picture when the picture is written (1601).** The scaler named the 8-bit ring picture
  for a packed preview surface before writing it; a swap that still carried the surface from its last use showed the
  new picture half written ("swapped while written", 2 in the 15 minutes).
- **A tool (1603): `lv:shotms MS`, `lv:shotarm N`.** The frame on the panel MS milliseconds after the next `lv:tap`
  (or the N-th frame the display is given after the next camera start) stays there until `lv:shot` has fetched it,
  8 s at most: what the panel shows for a few frames at a mode switch can be looked at. Ordinary screenshots come
  hundreds of milliseconds late and showed none of it. What it showed of the "first frame with artifacts" is under
  1605 below.
- **A tap on the picture always focuses (1604).** 1599 kept the lens for every request of the 60 frames after a start,
  and a tap on the picture in those two seconds is such a request: the second manual session has a tap 42 frames after
  a change of mode answered "AF kept" twice. The keeping now ends with the start's first climb, with a request that
  carries iOS's hold flag (a tap), and with focus windows that change after the start's own request. Checked: six taps
  a second after six changes of mode, six climbs. What the same run shows of 1599 itself: between Photo and Video it
  keeps nothing (16 requests, 16 climbs) - the two modes' focus windows differ in size and so does the sharpness
  number, which is compared with the last lock's; it only works for a restart in the same mode.
- **The hardware preview's first frames after a start are not handed on (1605).** The user's "first frame is the front
  camera upside down" at Time-lapse on the front camera -> Slo-mo: `lv:shotms` shows, 0.65-0.95 s after the tap and
  for several frames, the front camera's last picture drawn the back camera's way. Held frames with it: 8 of 24
  without the patch, 0 of 8 with it (same kernel, `lv_vfe_skip=0`: 4 of 8). The preview ring's buffers keep the last
  session's pictures, and a frame-done interrupt right after the pixel path is put on named such a buffer the newest
  whole frame. The first `lv_vfe_skip` (2) finished frames of a start are skipped; the tick has the raw path's picture
  (CPU conversion) meanwhile, as before the first hardware frame.
  The "first frame with artifacts" at Photo <-> Video is the same stale buffer: the two modes' hardware pictures have
  another row length (1664 x 1244 and 2000 x 1116), and the last session's picture read with this session's is fine
  vertical streaks over the whole preview - leaning one way at Photo -> Video, the other way back, a green band where
  the old picture ends - under the blurred snapshot that Camera fades out. Held frames with streaks: 14 of some 110
  without the patch, 2 of 16 on the patched kernel with `lv_vfe_skip=0`, 0 of 40 with the default. (Not the
  compositor: the streaks are there with frame compression, compressed texture uploads and the draw memo off, and the
  GL trace of a switch draws nothing of the kind. The single-pass blur function that CoreAnimation's OpenGL ES
  renderer lacks is no defect either: asked for it, the renderer says no and CoreAnimation blurs in two passes.)
- **The lens stays where it is when the mode changes (1606).** The user: "the lens is heard". The actuator is set up
  the same way by all three module makers' libraries, and the microphone hardly sees a climb (48-52 against a floor
  of 42-50; the full scan of a camera start: 61-75): what is heard is the number of moves. A tour of 17 mode starts
  (Photo <-> Video four times, Photo <-> Portrait three times, a tap on the picture) moved the lens at 13 of them, for
  two reasons.
  The sharpness number belongs to the mode's picture: with the lens at one position, one scene measures 26368 in
  Video's picture (2304 x 1296) where Photo's (1504 x 1128) measured 32768, so 1599's comparison with the last lock
  failed at every change between the two. A table now keeps a gain per picture size. It is learned from a climb that
  starts at the lock of another picture in about the same light and ends within `lv_af_gain_codes` (8) lens codes of
  its start: the lens was in focus all along, so the two numbers are one scene's. The comparison takes the lock's
  number scaled by the two gains (the log: "... from 2304x1296: expected N").
  Portrait sends a second set of focus windows shortly after its start, and that was taken for a zoom (a "zoomed"
  climb at every start). A start's first windows, and later ones about the same middle within the start's keep time,
  are now the mode's own; a tap ends that as it ends the keeping.
  The same tour on the patched kernel: 4 moves - the climb the gain is learned from, the tap, and the two starts after
  the tap, whose lock was measured in the tap's window - and none at Portrait; Photo <-> Video kept 7 times of 7, the
  measured number within 2 % of the expected one. Six taps a second after six changes of mode: six climbs, as with
  1604. `lv_af_gain=0`: as before.
- **That manual session was a hot one.** It began at a battery temperature of 45-46 C after an hour of test runs: iOS
  cut the package power target from 3.6 to 1.2 W and the Gold cores stood at 1113 MHz in half of the seconds. "The
  camera works worse" was that, not the kernel. A manual check needs a phone that has cooled.

Regression on 1598-1602 (capture run, tour over the modes, Slo-mo after Panorama): no restart, no tick complaint, 16
stills, Slo-mo at 60.0.

Regression on 1604 + 1605 (the same three runs, a hot phone: battery 46 C): no restart, Slo-mo at 60.0, Portrait
14.4-15.0 on the screen. Two "a frame tick took" lines (302 and 312 ms against a limit of 300) at the two photo series
of the capture run; the series take 268-277 ms as in older runs, which stayed just under the limit. That run ended in
Slo-mo, not Time-lapse (two of three mode taps after the second series were not taken), so it has 12 stills and no
time-lapse ones; not repeated on a cool phone yet.

Regression on 1606 and the userland's lazy packed textures and first-frame rule (docs/VIDEO-PLAN.md; the same three
runs, battery 44-46 C, at night with the flash badge lit: photos are single flash stills, no series): no restart, no
tick complaint, Slo-mo at 60.0, Portrait 16.7-17.0 on the screen.

Regression on 1607 (the same three runs, battery 44-46 C, at night): no restart, no tick complaint, Slo-mo at 60.0,
Portrait 16.5-16.8 on the screen.
