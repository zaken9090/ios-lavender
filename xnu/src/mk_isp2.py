"""lavender: AppleH10CamIn answers like an ISP with channels (patch 1384) - camera/flashlight bring-up.

H10ISP.mediacapture builds its capture streams from the ISP: ISP_GetNumChannels (selector 39) and then
H10ISPDevice::CacheDeviceConfigs sends firmware commands through ISP_SendCommand (selector 10; scalars:
the command buffer's user address, its length, ...). The buffer: u16 opcode at +4, arguments from +8;
the reply is written into the same buffer. With 0 channels there is no stream, so the flashlight
(H10ISP SetTorchLevel: returns at once unless the channel info says it has a torch) never reaches the
ISP. The commands seen in CacheDeviceConfigs:
  0x003 (0x1c bytes)  +8 timestamp frequency, +0xc channel count
  0x10d (0xfc)        channel info of channel +8: +0x3c torch present, +0x60 number of configs
  0x106 (0xb0)        config +0xc of channel +8: 0xa0 bytes from +0x10
  0x142 (0x48)        per-config extra
lv_isp_ch=N (default 1: the rear camera with the flash) channels; every command is logged ("LV ISP: cmd")
with its opcode, the unknown ones answered with zeros.

usage: python mk_isp2.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''IOReturn
AppleH10CamInUserClient::externalMethod(''', '''/* lavender (xnu/src/mk_isp2.py): firmware commands answered like an ISP with lv_isp_ch channels */
static uint32_t s_isp_ch = 1;

static void
isp_put32(uint8_t *b, uint32_t len, uint32_t off, uint32_t v)
{
	if (off + 4 <= len) {
		memcpy(b + off, &v, 4);
	}
}

static IOReturn
isp_command(const char *who, uint64_t uaddr, uint64_t ulen)
{
	uint8_t buf[0x400];
	uint32_t len = ulen > sizeof(buf) ? (uint32_t)sizeof(buf) : (uint32_t)ulen;
	if (uaddr == 0 || len < 8) {
		LOG("cmd by %s: buffer %llx len %llu: not taken", who, (unsigned long long)uaddr, (unsigned long long)ulen);
		return kIOReturnBadArgument;
	}
	int err = copyin((user_addr_t)uaddr, buf, len);
	if (err != 0) {
		LOG("cmd by %s: copyin %llx len %u: %d", who, (unsigned long long)uaddr, len, err);
		return kIOReturnBadArgument;
	}
	uint16_t op;
	uint32_t a0 = 0, a1 = 0;
	memcpy(&op, buf + 4, 2);
	if (len >= 12) {
		memcpy(&a0, buf + 8, 4);
	}
	if (len >= 16) {
		memcpy(&a1, buf + 12, 4);
	}
	const char *what = "unknown, zeros";
	switch (op) {
	case 0x003:
		isp_put32(buf, len, 8, 24000000);
		isp_put32(buf, len, 12, s_isp_ch);
		what = "config: 24 MHz timestamps, channels";
		break;
	case 0x10d:
		if (a0 < s_isp_ch) {
			isp_put32(buf, len, 0x3c, a0 == 0 ? 1 : 0);
			isp_put32(buf, len, 0x60, 1);
		}
		what = "channel info: torch on channel 0, 1 config";
		break;
	case 0x106:
		what = "camera config (zeros)";
		break;
	case 0x142:
		what = "config extra (zeros)";
		break;
	default:
		break;
	}
	LOG("cmd by %s: op %#x len %u args %u %u -> %s", who, op, len, a0, a1, what);
	err = copyout(buf, (user_addr_t)uaddr, len);
	return err == 0 ? kIOReturnSuccess : kIOReturnBadArgument;
}

IOReturn
AppleH10CamInUserClient::externalMethod(''')

sub('''	if (args->structureOutput != NULL && args->structureOutputSize != 0) {
		bzero(args->structureOutput, args->structureOutputSize);
	}
	return kIOReturnSuccess;
}''', '''	if (args->structureOutput != NULL && args->structureOutputSize != 0) {
		bzero(args->structureOutput, args->structureOutputSize);
	}
	if (selector == 39 && args->scalarOutputCount >= 1) {
		args->scalarOutput[0] = s_isp_ch;               /* ISP_GetNumChannels */
	}
	if (selector == 10 && args->scalarInputCount >= 2) {
		return isp_command(fWho, args->scalarInput[0], args->scalarInput[1]);
	}
	return kIOReturnSuccess;
}''')

sub('''	PE_parse_boot_argn("lv_isp_log", &s_isp_log, sizeof(s_isp_log));''', '''	PE_parse_boot_argn("lv_isp_log", &s_isp_log, sizeof(s_isp_log));
	PE_parse_boot_argn("lv_isp_ch", &s_isp_ch, sizeof(s_isp_ch));''')
open(path, 'w', newline='\n').write(s)
print('mk_isp2: ok')
