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

Empty successes were not enough: after each round every QMI client of CommCenter was released and made again
(47 rounds in 5 min). Cause (locationd's own os_log, OS_ACTIVITY_DT_MODE + sweetstderr=locationd, run gp5):
"Invalid QMI_PDS_GET_GPS_SERVICE_VERSION response", then CLTelephonyService::resetModem ("locationd Invalid
Data"); a QMI error answer resets it too. From locationd's CLQmiPdsManager::handleResponse only two of the init
responses carry data it checks:
- 0x36 GET_GPS_SERVICE_VERSION (parseGetGpsServiceVersion): TLV 0x01 = major u8, minor u8 (any version is taken).
- 0x20 GET_GPS_SERVICE_STATE (parseGpsServiceState): TLV 0x01 = enabled u8, tracking state u8 (1 inactive,
  2 active), optional TLV 0x10 u64; the kernel answers with the state the last 0x21 set.
The others only log. With these two (xnu 1293 now) the 27 init requests pass once and CommCenter stays quiet
(run gp6, kernel run-47810647073). Error codes 0x1a/0x46/0x4b/0x4c count as benign in handleResponse.

## Step 2: positions from LOC as PDS reports (xnu 1295, mk_pdsloc.py, with lv_pds=1)

While locationd has the GPS service (0x21) and auto tracking (0x31) on, the kernel runs LOC session 2 on its own
port and turns every LOC position report (0x24) into a PDS EVENT_REPORT indication (0x01): TLV 0x12 session status
(0 done, 1 in progress) and, for a finished fix, TLV 0x13 - the 105-byte parsed position that
CLQmiPdsManager::unpackTlvToFixData reads (valid mask; calendar time from the LOC UTC ms; leap seconds; time
uncertainty; latitude/longitude double; 12 floats: altitude WGS84/MSL, speeds, heading, uncertainties; confidence;
PDOP/HDOP/VDOP; mode). Values are copied bit for bit; no position is logged. lv_pds_fix=0 sends the status only.
Built (run-47810647073), not seen working yet: locationd never asks for tracking, see below.

## Blocked: locationd's main queue waits for FairPlay

Location Services are off on the phone and cannot be switched on: Settings' Privacy & Security page never opens
(also with lv_pds=0). lv:wait (xnu 1296, diagnostics: per thread the turnstile chain to the owner, user backtrace)
shows the chain (run gp13): Preferences' loader thread waits in a sync NSXPC call to passd; passd waits on
locationd; locationd's threads wait for its main queue, whose thread sits in an obfuscated FairPlay MIG call
(msgh_id 0x1513) to a port launchd holds - fairplayd.H2, which exits at once without Apple's FairPlayIOKit driver
(the CLMescalSigner hang known from METAL-PLAN). FairPlay is DRM with device keys: no stand-in. Until locationd's
main queue gets past it, no CoreLocation client gets a location, GPS or not.

## Step 0: does the modem's GNSS work? (xnu 1294, mk_locprobe.py, lv_loc_probe=N)

The kernel opens its own port to LOC, registers for events (mask 0x187), starts a 1 s periodic session for N s
and logs engine state, NMEA statistics (GSV satellites and SNR, GGA quality and satellites used; no position)
and the position reports rounded to 0.01 degree. Runs gp1, gp2 (indoors, on the desk, kernel run-47800757907):
both accepted, engine on in 40 ms, about 7 NMEA sentences a second, an intermediate position report every
0.9 s (status "in progress", the modem's coarse/cached position, no uncertainty), but in 240 s no satellite in
view and no SNR at all, no fix; no 0x25 SV reports with mask 0x187.

Open: the same probe with sky view (MANUAL-CHECKS item 11) tells whether the RF path works (satellites with SNR)
or needs something from the AP side (LNA supply, XTRA/time injection).
