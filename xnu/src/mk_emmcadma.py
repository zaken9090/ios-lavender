"""lavender: eMMC transfers of up to 1 MiB per command through an ADMA2 descriptor chain (patch 1313).

The eMMC driver (patch 1002) used one ADMA2 descriptor per command: 16-bit length, so at most
120 sectors (60 KiB) a command; a 1 MiB read was 18 commands, each with its own command,
response, transfer and polls. Now a command carries up to lv_emmc_kb KiB through a chain of
32 KiB descriptors. The host (SDHCI 3.00, 64-bit ADMA2, no v4 mode) should read 12-byte
descriptors (attribute+length, 64-bit address); with 16-byte ones it stopped at the second
with an ADMA fetch error (run ec1x).

The chain is checked before use: at start the driver reads 512 KiB of the user area both ways
(old single-descriptor commands, then one chained command) and compares. Any error or
difference: back to 60 KiB, logged.

Run ec2x (1024 KiB): reads 95-105 MB/s instead of 60-68, the same 1.8 GB of boot reads, seconds
with the card >80 % busy 28 -> 16.

boot-args: lv_emmc_kb=60..1024 (default 1024; 60 = as before); lv_emmc_adesc=12|16.

usage: python mk_emmcadma.py XNU_TREE   (after mk_emmcwait.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/sweet_ufs.c'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (old, s.count(old))
    s = s.replace(old, new)


rep('''/* lavender: lv_emmc_spin_us / lv_emmc_nap_us / lv_emmc_log (xnu/src/mk_emmcwait.py) */''',
    '''/* lavender: lv_emmc_kb (xnu/src/mk_emmcadma.py): sectors per command; > MMC_MAX_SECTORS = a chain */
static uint32_t lv_emmc_max_sect = MMC_MAX_SECTORS;
static uint32_t lv_emmc_adesc = 12;     /* descriptor bytes: 12 = 64-bit ADMA2 on an SDHCI 3.00 host, or 16 */
#define LV_ADMA_CHUNK           64u             /* sectors per chained descriptor (32 KiB) */
#define ADMA_VALID_TRAN         0x21u

/* lavender: lv_emmc_spin_us / lv_emmc_nap_us / lv_emmc_log (xnu/src/mk_emmcwait.py) */''')

rep('''	if (nsect) {
		volatile uint32_t *d = (volatile uint32_t *)(su.dma + DMA_DESC);
		uint64_t pa = su.dma_pa + DMA_BOUNCE + buf;
		d[0] = ADMA_VALID_END_TRAN | (nsect * MMC_SECTOR) << 16;
		d[1] = (uint32_t)pa;
		d[2] = (uint32_t)(pa >> 32);
		d[3] = 0;
		dma_sync(DMA_DESC, 16);''', '''	if (nsect) {
		volatile uint32_t *d = (volatile uint32_t *)(su.dma + DMA_DESC);
		uint64_t pa = su.dma_pa + DMA_BOUNCE + buf;
		uint32_t ndesc = 1;
		if (nsect <= MMC_MAX_SECTORS) {
			d[0] = ADMA_VALID_END_TRAN | (nsect * MMC_SECTOR) << 16;
			d[1] = (uint32_t)pa;
			d[2] = (uint32_t)(pa >> 32);
			d[3] = 0;
		} else {
			/* lavender (mk_emmcadma.py): a chain of 32 KiB descriptors, lv_emmc_adesc bytes each */
			ndesc = 0;
			for (uint32_t at = 0; at < nsect; at += LV_ADMA_CHUNK, ndesc++) {
				uint32_t n = MIN(nsect - at, LV_ADMA_CHUNK);
				uint64_t p = pa + (uint64_t)at * MMC_SECTOR;
				volatile uint32_t *e = d + (lv_emmc_adesc / 4) * ndesc;
				e[0] = (at + n >= nsect ? ADMA_VALID_END_TRAN : ADMA_VALID_TRAN) | (n * MMC_SECTOR) << 16;
				e[1] = (uint32_t)p;
				e[2] = (uint32_t)(p >> 32);
				if (lv_emmc_adesc == 16) {
					e[3] = 0;
				}
			}
		}
		dma_sync(DMA_DESC, 16 * ndesc);         /* (covers 12-byte entries too) */''')

rep('''		uint32_t n = MIN(nsect - done, MMC_MAX_SECTORS);''',
    '''		uint32_t n = MIN(nsect - done, lv_emmc_max_sect);     /* lavender: mk_emmcadma.py */''')

# the check, once the partition is known (still under the lock in init)
rep('''	if (!error) {
		error = ufs_find_partition(want);
	}
	lck_mtx_unlock(&sweet_ufs_lock);''', '''	if (!error) {
		error = ufs_find_partition(want);
	}
	if (!error) {
		lv_emmc_chain_check();          /* lavender: mk_emmcadma.py */
	}
	lck_mtx_unlock(&sweet_ufs_lock);''')

rep('''static int
sweet_ufs_init(void)
{''', '''/*
 * lavender (mk_emmcadma.py): 512 KiB of the user area read with single descriptors into the
 * bounce buffer's first half, then with one chained command into its second half; the chain
 * is used only if both match.
 */
static void
lv_emmc_chain_check(void)
{
	uint32_t kb = 1024;
	PE_parse_boot_argn("lv_emmc_kb", &kb, sizeof(kb));
	PE_parse_boot_argn("lv_emmc_adesc", &lv_emmc_adesc, sizeof(lv_emmc_adesc));
	if (lv_emmc_adesc != 16) {
		lv_emmc_adesc = 12;
	}
	if (kb > BOUNCE_SIZE / 1024) {
		kb = BOUNCE_SIZE / 1024;
	}
	uint32_t want = kb * 1024 / MMC_SECTOR;
	if (want <= MMC_MAX_SECTORS) {
		return;
	}
	const uint32_t half = BOUNCE_SIZE / 2, ns = half / MMC_SECTOR;
	uint64_t sector = su.first_block * SECTORS_PER_BLOCK;
	uint8_t *b = (uint8_t *)(su.dma + DMA_BOUNCE);
	int e1 = 0, e2;
	for (uint32_t done = 0; !e1 && done < ns; done += MMC_MAX_SECTORS) {
		uint32_t n = MIN(ns - done, MMC_MAX_SECTORS);
		e1 = mmc_cmd(n > 1 ? 18 : 17, (uint32_t)(sector + done), R1,
		    XFER_DMA | XFER_BLOCK_COUNT | XFER_READ | (n > 1 ? XFER_MULTI | XFER_AUTO_CMD12 : 0),
		    n, done * MMC_SECTOR, NULL);
	}
	memset(b + half, 0x5a, half);
	dma_sync(DMA_BOUNCE + half, half);
	e2 = e1 ? EIO : mmc_cmd(18, (uint32_t)sector, R1, XFER_DMA | XFER_BLOCK_COUNT | XFER_READ | XFER_MULTI |
	    XFER_AUTO_CMD12, ns, half, NULL);
	if (e2 && !e1) {
		/*
		 * A chain that failed can leave the card in the data state (no auto CMD12 went out): the
		 * next reads failed too (ec1x). CMD12 STOP_TRANSMISSION, then a plain read must work.
		 */
		(void)mmc_cmd(12, 0, R1B, 0, 0, 0, NULL);
		int e3 = mmc_cmd(17, (uint32_t)sector, R1, XFER_DMA | XFER_BLOCK_COUNT | XFER_READ, 1, 0, NULL);
		printf("SWEET EMMC: after the failed chain: stop sent, a plain read %d\\n", e3);
	}
	bool same = !e1 && !e2 && memcmp(b, b + half, half) == 0;
	printf("SWEET EMMC: chained ADMA2 check (512 KiB, %u-byte descriptors): single %d, chain %d, %s -> %u KiB a command\\n",
	    lv_emmc_adesc, e1, e2, same ? "same data" : "DIFFERENT", same ? kb : 60);
	if (same) {
		lv_emmc_max_sect = want;
	}
}

static int
sweet_ufs_init(void)
{''')

open(path, 'w', newline='\n').write(s)
print('ok')
