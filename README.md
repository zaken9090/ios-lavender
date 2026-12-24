# ios-lavender

An experimental port of iOS 16.7.16 (XNU 8796, iPhone X user space) to the Xiaomi Redmi Note 7
(`lavender`, Qualcomm SDM660). A research project: it shows how far Apple's unmodified user space can be
carried on foreign hardware when the kernel offers the services that user space expects. It is not a
daily driver and there is nothing here to install with one command.

**Status, 2026-12-23:** the phone boots to the lock screen and the home screen on all eight cores, with the
display, touch, GPU-drawn interface, Wi-Fi, Bluetooth audio, sound, sensors, hardware video decoding and
both cameras working. Cellular service, location and everything behind Apple's device attestation do not
work - see [What does not work](#what-does-not-work).

## What works

| Area | State | Notes |
|---|---|---|
| Boot | works | ABL -> `fastboot boot` shim -> XNU + a generated Apple Device Tree -> the iOS root in `userdata`. Nothing replaces Android's boot chain |
| CPU | works | all eight cores: Gold (A73 class) on 16 KiB pages, Silver (A53 class, no 16 KiB granule) on a 4 KiB mirror of the same address spaces ([MIXED-GRANULE](docs/MIXED-GRANULE.md)). Clock and voltage follow the load on both clusters |
| Memory | works | 3.2 GB for iOS, the rest for the firmware regions and the GPU pool |
| Storage | works | eMMC (SDHCI) driver, 52 GiB volume |
| Display | works | Tianma NT36672A 1080x2340 at 60 Hz through MDP5; the interface is drawn at the iPhone X's 1125x2436 and scaled. Backlight, panel sleep and wake, fades |
| Touch | works | Novatek, interrupt driven |
| GPU, interface | works | Adreno 512 through Mesa's freedreno (a5xx) under an OpenGL ES layer that stands in for Apple's GPU driver; Core Animation draws on it. UBWC, dynamic GPU clock ([GPU-PLAN](docs/GPU-PLAN.md), [UBWC-A5XX](docs/UBWC-A5XX.md)) |
| Metal | works for what uses it | an implementation of the Metal API on the same Mesa driver (compute and render), on by default for the processes that need it: the camera pipeline, the photo library, wallpapers ([METAL-PLAN](docs/METAL-PLAN.md)) |
| Video | works | H.264 and HEVC up to 1080p60 by the SoC's decoder (Venus) behind Apple's decoder interface; the picture goes to the panel as an MDP overlay ([VIDEO-PLAN](docs/VIDEO-PLAN.md)) |
| Camera | works | back and front cameras in every mode of the Camera application: Photo (12 MP, HDR, Live Photo), Portrait with blur, Square, Panorama, Video, Slo-mo, Time-lapse; autofocus, zoom, flash and torch. The image path is the SoC's own ISP, noise reduction and JPEG blocks ([CAMERA-ISP](docs/CAMERA-ISP.md)) |
| Sound | works | speaker (MAX98927), earpiece, headphone jack with detection, microphones, through the ADSP ([AUDIO-PLAN](docs/AUDIO-PLAN.md)) |
| Wi-Fi | works | WCN3990 behind Apple's 802.11 interface: scan, WPA2, 40 MHz channels, 50+ Mbit/s, power save |
| Bluetooth | partly | pairing and A2DP audio to a speaker ([BT-PLAN](docs/BT-PLAN.md)); other profiles not verified |
| Sensors | works | accelerometer, gyroscope and the light sensor through the sensor hub: the screen rotates, the brightness follows the room's light; proximity during a call not verified |
| Haptics, torch | works | the vibration motor as iOS's actuator; the flashlight with its brightness levels |
| Battery, heat | works | gauge and charging state; 33 temperature sensors go to iOS's thermal daemon, and its limits drive the CPU and GPU clocks |
| USB | partly | device mode with a log and command channel for development; Apple's multiplexer transport is there, pairing with a computer is not (see below) |
| Safari | works | with the JIT; pages are CPU-bound on this chip |

Measured on the test unit: Settings scrolls at 60 frames a second and the home screen at 45-57; Speedometer
2.1 gives about 30; the camera preview runs at 30 frames a second (60 in Slo-mo) and Portrait at about 16;
with the display off the phone draws about 0.6 W.

## What does not work

- **Cellular.** The modem starts and registers on LTE, but iOS stays in "SOS": the baseband side of
  activation is signed by Apple. No calls, SMS or mobile data ([MODEM-PLAN](docs/MODEM-PLAN.md)).
- **Anything behind FairPlay / device attestation.** The App Store, pairing with a computer over USB and
  the location service wait for a component this project does not replace or imitate.
- **GPS.** The receiver is initialised, but the location service above it does not come up
  ([GPS-PLAN](docs/GPS-PLAN.md)).
- **Installing applications.** Only what the system image contains runs; a way to install is planned.
- **Not started:** the fingerprint reader, the infrared emitter, FM radio. Face ID and the other iPhone X
  hardware that this phone does not have stay absent.
- **Rough edges.** Portrait's preview is limited by the GPU; a long camera session warms the phone until
  iOS throttles it; the first minute after boot is busy.

[LEFTOVERS](docs/LEFTOVERS.md) lists every workaround, diagnostic and unfinished try that is still in
the kernel or the image, patch by patch.

## How it is built

- **Shim** (`shim/`): the first stage that ABL starts as a boot image. ABL enters it on a Silver
  core; it starts a Gold core with a 16 KiB-page MMU, raises its clock and hands XNU its boot arguments and
  device tree.
- **Kernel** (`xnu/`): Apple's open-source XNU with a patch series (`xnu/patches/`, some 580 patches numbered
  from 1000) that adds the platform and every driver - nothing is loaded as a kernel extension. Each
  patch is generated by a script in `xnu/src/` that says in its header what it changes and why. Where iOS
  expects one of Apple's drivers, the port offers a service with the same name and interface (audio,
  the display's framebuffer, the video decoder, the camera, the thermal controls, the 802.11 interface) so
  that the user space takes its normal path.
- **User space** (`userland/`): the iOS root itself is Apple's and is not in this repository. What is
  added: Mesa with patches (`userland/mesa/`), the OpenGL ES layer under Core Animation
  (`userland/gpu/`), the Metal implementation (`userland/metal/`) and a small library for the Camera
  application's mode dial (`userland/camera/`). The kernel installs these into the root at boot.
- **Tools** (`tools/`): the device-tree generator (`mkadt.py`), payload and boot-image builders, and the
  test bench - scripted touches and screenshots over USB (`steps.py`), frame statistics (`bench.py`,
  `late.py`), log and symbol helpers.
- **CI** (`.github/workflows/`): `xnu.yml` builds the kernel on macOS runners, `userland.yml` the
  user-space pieces.

Every tunable is a boot argument with a default, so a change can be switched off and measured against
what was there before.

## Repository layout

```
shim/                first-stage loader started by `fastboot boot`
xnu/patches/         the patch series on top of Apple's XNU
xnu/src/             one generator per patch (the readable form of the series)
userland/mesa/       patches for Mesa (freedreno a5xx)
userland/gpu/        the OpenGL ES layer for Core Animation
userland/metal/      the Metal implementation
userland/camera/     the Camera application's mode dial
tools/               device tree, images, test bench, measurements
tests/               host tests for the NEON image routines
docs/                design notes and results, one file per subsystem
```

## Documents

| File | About |
|---|---|
| [HARDWARE](docs/HARDWARE.md) | measured facts about the phone |
| [AUDIT](docs/AUDIT.md) | what was known from earlier ports before this one began |
| [PLAN](docs/PLAN.md), [CORES](docs/CORES.md) | the work plan; how iOS uses efficiency cores and what the Silver cluster needed |
| [MIXED-GRANULE](docs/MIXED-GRANULE.md) | two page sizes in one kernel |
| [GPU-PLAN](docs/GPU-PLAN.md), [UBWC-A5XX](docs/UBWC-A5XX.md) | the Adreno 512 under Core Animation; compressed surfaces |
| [METAL-PLAN](docs/METAL-PLAN.md) | Metal on Mesa |
| [VIDEO-PLAN](docs/VIDEO-PLAN.md) | hardware video decoding |
| [CAMERA-ISP](docs/CAMERA-ISP.md), [ANDROID-CAPTURE](docs/ANDROID-CAPTURE.md) | the camera through the SoC's blocks; how the reference data was captured |
| [AUDIO-PLAN](docs/AUDIO-PLAN.md), [APR-PLAYBACK](docs/APR-PLAYBACK.md), [IOAUDIO2-ABI](docs/IOAUDIO2-ABI.md), [MAX98927](docs/MAX98927.md) | sound |
| [MODEM-PLAN](docs/MODEM-PLAN.md), [ABP-ABI](docs/ABP-ABI.md), [BT-PLAN](docs/BT-PLAN.md), [GPS-PLAN](docs/GPS-PLAN.md) | modem and Wi-Fi, Bluetooth, GPS |
| [LEFTOVERS](docs/LEFTOVERS.md) | what is still a workaround or a diagnostic |

## Running it

There are no ready images. To repeat the work you need a Redmi Note 7 with an unlocked bootloader, an iOS
16.7.16 root for the iPhone X that you obtained yourself, the kernel and user-space builds from CI, and the
tools here to make the device tree and the boot image. Each start is a `fastboot boot`; the iOS root lives
in `userdata`, so Android's data is erased, while the phone's own boot chain, modem and calibration
partitions are left as they are. Expect to read the documents first.

## What is not in this repository

No Apple firmware, IPSW contents, shader or kernel caches, no vendor firmware or camera tuning data, and no
device-unique data (IMEI, serial numbers, `persist`, modem storage). The documents describe mechanisms,
not Apple's tables.

## Credits

Based on the approach of [MakrSas/ios-topaz](https://github.com/MakrSas/ios-topaz) (itself derived from
`dipa-studio/ios-sweet` and HackiOS). The kernel is Apple's open-source XNU; the GPU driver is
[Mesa](https://www.mesa3d.org/)'s freedreno. Each keeps its own licence.
