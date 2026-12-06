# BT-PLAN: Bluetooth on lavender (WCN3990 BT over UART) for iOS 16.7.16 (iPhone X user space)

## Hardware (stock device tree)

- `bt_wcn3990`: supplies PM660 L9 1.8 V (core), L6 1.3 V (PA), L19 3.3 V (LDO), PM660L BOB pin (chip power); clock RF_CLK1. Same rails and clock as the Wi-Fi part.
- UART `uart@c1af000` (BLSP2 UART1, UARTDM v1.4, BAM at 0xc184000 not used), GPIO 16 TX, 17 RX, 18 CTS, 19 RFR (TLMM centre tile 0x03500000, function 1 "blsp_uart5"). GCC: blsp2_uart1_apps_clk_src RCG2 at 0x2700c, branch 0x27004, blsp2_ahb vote 0x52004 bit 15.
- Firmware: partition `bluetooth` (mmcblk0p38), FAT16 with 4096-byte sectors: image/crbtfw21.tlv (rampatch) + crnv21.bin (NVM) for WCN3990 2.1 (also 1.1/2.0 and "ap" variants).
- Bluetooth address: modem NV item 447 (read via DIAG, xnu 1084; stored reversed).
- Linux bring-up (hci_qca/btqca): rails on; host 2400 baud, pulse 0xC0 (off); host 115200, pulse 0xFC (on); 100 ms; EDL version 0xFC00 {0x19} -> vendor event; rampatch + NVM as TLV segments (0xFC00 {0x1E, len, data}); baud change; set BD_ADDR (NVM tag 2 via 0xFC0B, or 0xFC14); HCI reset.

## What iOS expects (analysis of bluetoothd, BlueTool, the D22 kernel cache)

- bluetoothd: local address from env BT_DEVICE_ADDRESS, else the IORegistry service named "marconi-bt"/"bluetooth" (`local-mac-address`, 6 bytes, all-zero = "No bluetooth on this device", exit). Port check: /dev/cu.bluetooth or /dev/uart.bluetooth, or that service. Transport from env BT_HCI_TRANSPORT or the node's `transport-encoding` (D22: 3 = H4BC, driver POSIX) and `transport-speed` (D22: 3000000).
- Data path on D22: kernel control socket "com.apple.uart.sk.bluetooth" (AppleOnboardSerial; Skywalk channel via sockopts IOAOSSKYSETCHANNELSPEC/GETCHANNELUUID). With BT_HCI_TRANSPORT="H4BC:POSIX:<name>,<speed>" bluetoothd uses plain read/write on control <name> instead.
- BlueTool (`/usr/sbin/BlueTool -R`, XPC com.apple.BlueTool) boots the chip for bluetoothd: kernel control "com.apple.uart.bluetooth" (termios via sockopts level 2), /dev/btpoweroff (open = off, close = on), /dev/btwake. Script: power cycle, HCI reset, 0xFC18 baud, 0xFC2E Download_Minidriver + 835 x 0xFC4C Write_RAM + 0xFC4E Launch_RAM (Broadcom firmware built into BlueTool), 0xFC18, 0xFC01 Write_BD_ADDR, name, 0xFD18/0xFD97/0xFD1E calibration, power table, 0xFC27 sleep mode. Every reply: Command Complete, status 0.
- Chip identification: HCI_Read_Local_Version must report manufacturer 15 (Broadcom) and LMP subversion 0x420E (BCM4357B1); MobileGestalt ProductHash / WifiVendor pick the script.

## Plan

- B1 (xnu 1085): power, UART, pulses, EDL version, HCI reset, local version - logged.
- B1 result (xnu 1087): with RTS/CTS on after the pulses the chip answers HCI (manufacturer 0x1D).
- B2 (xnu 1088, in test): UARTDM stale/SNAP receive, FAT16 reader, rampatch + NVM (tag 17 baud 115200, tag 27 deep sleep off), address via 0xFC14; 3 Mbit/s later.
- B2 result (xnu 1088-1093): crnv21.bin is a type-4 container (BT NVM type 2 + FM NVM type 3); the BT NVM's tag 17 holds baud 0x11 (3.2 Mbit/s) - edited to 115200, no in-band sleep. After rampatch + NVM: NOP Command Complete, HCI_Reset 0, Read_Local_Version HCI 9 / LMP 9 / manufacturer 0x1D / subversion 0x2BE. 0xFC14 takes the address in written order (NV 447 is stored reversed); Read_BD_ADDR confirms.
- B3 (xnu 1093-1095): mkadt.py --bt adds arm-io/uart1/bluetooth (D22 props, zero address); the kernel writes local-mac-address and publishes nubs for uart1's children; kernel control com.apple.uart.bluetooth (stream, TIOCGETA/TIOCSETA sockopts at level 2, raw H4); vendor opcodes >= 0xFC00 answered locally. bluetoothd job env BT_HCI_TRANSPORT=H4BC:POSIX:com.apple.uart.bluetooth,3000000 (local launchd.plist) avoids Skywalk. Result: bluetoothd reads the address and transport 3, asks BlueTool "boot"; BlueTool finds platform fd079b29... but MobileGestalt WifiVendor fails (Manufacturer -1, chip null) -> no firmware entry, "No WiFi - Iteration N".
- B4 (xnu 1096-1103): AppleOLYHAL service with vendor-id "Murata" (MobileGestalt WifiVendor -> BlueTool picks the D22 entry, fwPos 30); RX cut into whole H4 packets; Qualcomm debug ACL (handle 0x2EDC/0x2EDD) kept in the kernel; Read_Local_Version reported as manufacturer 15 / subversion 0x420E; Read_Local_Supported_Commands gets octet 18 bits 2/3 and 0x0C5A/0x0C5B are answered locally; vendor opcodes answered with status 0 + echo of their parameters (Broadcom meta VSCs check the sub-opcode). Result: BlueTool boot + init = 0, bluetoothd "Stack initialization complete", STACK_READY, LE/AFH/antenna VSCs status 0. Open: Settings shows no Bluetooth row; host UART still 115200 (termios 3000000 ignored); RX polled every 1 ms (power).
- B5 (xnu 1104-1115): /chosen mac-address-bluetooth0 / -wifi0 (MobileGestalt "bluetooth" capability -> Settings row; lv_mgreset=1 renames the MG cache once); receive fix: IPR.RXSTALE_LAST (1112) + DMRX/stale re-armed after every batch as Linux msm_handle_rx_dm (1113) - before, after the chip's long 0x2EDC debug ACL no stale event fired and partial last words stayed in the UART; tries 1106/1107-IMR-kept/1109/1090/1089/1110/1111 removed in 1114 (traces behind bt_debug=1); vendor answers = status + parameter echo + zeros to 32 bytes (1115; Broadcom parsers check minimum lengths, 0xFD1B FACTORY_CAL_READ_TABLE needs 2). Result e130: Settings > Bluetooth on, "discoverable as iPhone", scanning; bluetoothd receives LE advertisements.
- Run bp1 (xnu 1136, 2026-11-27): the user's headset is seen, connects, pairs (SSP, link key, encryption), SDP/HFP/A2DP connect, the headset plays its tone, then the link drops ("disconnected" on the phone); 1339 stray zero bytes in the receive path. 1137: outside a stale event only RXFS's full words are read. **Queued (user): retest the headset with 1137.**
- Open: pairing/audio test with a real device (user); stray 0x00 bytes logged now and then (rx: stray byte); host UART 115200 (BlueTool asks 3 Mbit/s); RX polled each 1 ms (interrupt later); BlueTool power off/on is a no-op (/dev/btpoweroff absent).
- Local userland change (not committed, Apple file): launchd.plist bluetoothd job env BT_HCI_TRANSPORT=H4BC:POSIX:com.apple.uart.bluetooth,3000000 and OS_ACTIVITY_DT_MODE=YES (BlueTool too) for logs.
- BlueTool contract (static analysis): device -D, wake on, power off/on (/dev/btpoweroff, absent = no-op), hci reset, FC18, FC2E + HCD records, FC01, 0x0C13, calibration, FC27; each must give Command Complete with ncmd 1, opcode, status 0; no version check.
- B2 goal: Qualcomm firmware (rampatch, NVM) from the bluetooth partition, BD address from NV 447, baud 3 Mbit/s with flow control; the controller answers standard HCI.
- B3: kernel side for iOS: the "bluetooth" registry node (address, transport-encoding 3), /dev/btpoweroff, /dev/btwake, kernel control "com.apple.uart.bluetooth" (and the Skywalk one, or the BT_HCI_TRANSPORT route), all on top of the B2 driver.
- B4: translation layer in the kernel control: Broadcom boot commands (FC18, FC2E, FC4C, FC4E, FC01, FC27, FD18/FD97/FD1E, ...) answered locally (FC01 -> Qualcomm address), Read_Local_Version rewritten (manufacturer 15, subversion 0x420E), Qualcomm vendor events and sleep bytes filtered; runtime Broadcom VSCs answered or refused.
- B5: Settings shows Bluetooth on, scan finds devices; pairing needs the user.
- Headset retest (2026-11-27, xnu 1149, run bt2): connects, then drops; the BT switch in Settings
  restarts. Cause: **bluetoothd crashes** (SIGSEGV, far 0) in `os_channel_get_fd(NULL)` from its
  "AudioSkywalkPipeReadLoop" thread, right after "Publishing audio device ... on a2dpHandle": the A2DP
  audio path goes through a Skywalk user-pipe nexus that bluetoothd creates itself ("Created skywalk
  nexus provider", AudioSkywalkProvider / nexus_controller); the channel open failed and was not
  checked. The decision is a virtual call ("Device supports Skywalk Path"). Next: bluetoothd's own log
  (sweetstderr=bluetoothd / OS_ACTIVITY_DT_MODE) for the nexus error, then the kernel's Skywalk
  user-pipe nexus (os_nexus_controller_create / os_channel_create) on our xnu. Symbols: WSL
  /root/dsc (ipsw), bluetoothd from /root/ipsw/os.dmg (apfs-fuse /mnt/os).
- 2026-12-01, xnu 1222 (mk_btfast.py, boot-arg lv_bt_speed, default 3200000; 115200 = as before): the host UART and the chip at
  3.2 Mbit/s, as Linux qca_set_speed for wcn3990 - before the rampatch: RTS down, EDL 0xFC48 {0x11}, host clock 51.2 MHz
  (GPLL0 * 32 / 375) with CSR 0xff, flow on, the chip's vendor event (ff 02 92 01) at the new speed; NVM tag 17 = 0x11. The
  receive stale timeout had to grow with it: 31 characters are 0.1 ms at 3.2 Mbit/s, several transfers ended between two
  1 ms polls and bytes went missing (run bf1: Read_Local_Version shifted by one, BlueTool restarting); 1023 characters
  (3.2 ms) fixed it. Run bf2: rampatch + NVM loaded at 3.2 Mbit/s, BlueTool init as before, Settings: Bluetooth on, scanning,
  a device found; stray bytes are all 0x00 between packets (215 in ~1 min of scanning), no packet stuck or shifted.
  **Queued (user): headset audio (A2DP) retest** - the link used to drop at 115200 (~11 KB/s, below SBC's ~40 KB/s).
- 2026-12-03, A2DP with the user's speaker (xnu 1233-1244, kernel run of 1243 tested: bu6). Three causes:
  1. Skywalk: bluetoothd's "nxprov_create: 1" / "Failed to alloc a nexus provider" (then the NULL channel crash above) was
     EPERM from `priv_check_cred` - PRIV_SKYWALK_* is now granted by `sweet_sandbox_priv_grant` to a process that carries the
     matching `com.apple.private.skywalk.*` entitlement (1233). `lv_sklog=1` (1232) sends Skywalk's SK_ERR lines to the USB log.
  2. UART receive count (1234-1238, 1241-1243; `bt_debug=2` traces the poll, 1235). At a stale event the bytes left are
     "SNAP - taken", but SNAP counts from the last stale event *or* from the moment the line went idle past the stale timeout
     with whole words read (no event comes for that), and the transfer's flushed last word (SNAP mod 4 bytes) can have later
     packets' words behind it in the FIFO. The poll keeps an idle mark (FIFO empty, no part word, three polls) and tries
     SNAP - taken, then SNAP - (taken - mark), then the FIFO's word count; a count longer than the FIFO's words waits for
     the words (up to three polls). Before: a pad byte after every packet ("stray byte 0x00"), now and then a byte lost or a
     packet taken apart (bluetoothd "orphan event", "restarting reason=635"; chip firmware segments with no answer).
  3. Not a fault: the ringtone preview in Settings (category 'crnp') is routed to the built-in speaker by iOS itself;
     other sounds ('csav') go to the A2DP port ("output ports: { 128 }", mediaserverd log through OS_ACTIVITY_DT_MODE=YES
     in its launchd job - local, not kept).
  Run bu6 (3.2 Mbit/s): firmware loaded, speaker "BTS 5612" connects from Settings, keyboard clicks start the stream
  ("AVDTP Received START - ACCEPT", "A2DP streaming ... on", 617-byte media packets), 0 stray / stuck / out-of-step lines,
  no bluetoothd exit. Auto-connect after boot is the speaker's call (it pages the phone when switched on): seen in run bu1.
  Run bu7 (xnu 1244, kernel run-47168482831): same result, and the user heard the keyboard clicks in the speaker.
  Run bu8: the speaker switched off and on with the phone up - Connection Request from it, accepted, A2DP device published:
  auto-connect works (bu6 / bu7 had no request: the speaker had been on for long).
- **Idle (xnu 1282, mk_btidle.py, kernel run-47680698603):** the receive loop read the UART every 1 ms for ever. With
  RTS/CTS on (auto RFR at 48) a quiet line can wait: after 200 empty passes with no packet half read it waits up to
  lv_bt_idle_ms (default 10; 1 = old), and every transmit wakes it and brings 1 ms polling back. Runs btA1/A2 (old)
  vs btB1/B2 (10 min screen off on battery): kernel_task 2.54/2.51 % -> 2.01/2.06 %, power within noise
  (887/833 vs 837/827 mW). Firmware load, bluetoothd connect, no stuck packets or overruns in 4 boots. A2DP to the
  speaker not re-checked (needs the speaker on: MANUAL-CHECKS).
