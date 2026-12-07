# GPS on lavender

## How iOS gets GNSS on the iPhone X (D22, iPhone10,3)

The Qualcomm-baseband iPhone X has no separate GNSS chip in use: locationd's `CLEurekaController` drives the
modem's GNSS over QMI PDS (Position Determination Service, type 0x06), through CommCenter's QMI proxy
(`CLQmiClientProxy`, `CLQmiPdsMessenger`). It is Apple's extended PDS: besides the standard event report it uses
Apple messages (consolidated NMEA, measurements, SV polynomials, time transfer, engine monitor, XO calibration,
DPO state, spoofing report, SUPL certificates). `CLGnssDaemonDevice` (gpsd, a separate receiver) is the other
device type in locationd.

The SDM660 modem (MPSS for this phone) has no PDS any more, only its successor QMI LOC (0x10, instance 2,
port 0x52 on node 0). Without anything else, GET_CLIENT_ID for 0x06 is refused and locationd has no GNSS device.

## Step 1: PDS discovery (xnu 1293, mk_pdsemu.py, lv_pds=1, default 0)

The QMUX bridge grants PDS clients as a service the kernel plays (like BSP, mk_bsp.py), lists PDS 1.0 in
GET_VERSION_INFO, logs each request and answers it with plain success. Run gp0 (kernel run-47791147783): the
client sends 26 requests in this order -
0x5f, 0x00 (reset), 0x36, 0x36, 0x49, 0x01 (set event report, 88 B: every report on), 0x7e, 0x7d, 0x5557,
0x27, 0x21 (set GPS service state), 0x31 (set auto tracking), 0x2d, 0x57 (96 B: sensor/INS settings), 0x40,
0x9f, 0xa1, 0x3f, 0x21, 0x34 (49 B: masks), 0x20 (get GPS service state), 0x5f, 0x8a, 0x93, 0x74, 0x83, 0xa9.

Empty successes are not enough: after each round every QMI client of CommCenter is released and made again
(47 rounds in 5 min, against 1 in a normal boot), so lv_pds stays 0. Next for PDS: the response layout each of
these messages needs (CommCenter / locationd libQMI parsers), then position from LOC.

## Step 0: does the modem's GNSS work? (xnu 1294, mk_locprobe.py, lv_loc_probe=N)

The kernel opens its own port to LOC, registers for events (mask 0x187), starts a 1 s periodic session for N s
and logs engine state, NMEA statistics (GSV satellites and SNR, GGA quality and satellites used; no position)
and the position reports rounded to 0.01 degree. Runs gp1, gp2 (indoors, on the desk, kernel run-47800757907):
both accepted, engine on in 40 ms, about 7 NMEA sentences a second, an intermediate position report every
0.9 s (status "in progress", the modem's coarse/cached position, no uncertainty), but in 240 s no satellite in
view and no SNR at all, no fix; no 0x25 SV reports with mask 0x187.

Open: the same probe with sky view (MANUAL-CHECKS item 11) tells whether the RF path works (satellites with SNR)
or needs something from the AP side (LNA supply, XTRA/time injection).
