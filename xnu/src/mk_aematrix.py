"""lavender: the frame metadata has the AE matrix: 16 x 16 mean levels of the picture.

The capture stack wants to know whether the scene stands still (face and object detection run less often then). It switches the
matrix on with command 0x820b and compares its row and column sums from frame to frame. Without the matrix it scales the whole
picture down and sums its pixels itself, at every frame: about 40 % of a Gold core in Photo.

The levels come from the samples the statistics take anyway. The AE section has the matrix' width at +0x250, its height at +0x251,
"valid" at +0x252 and 16 bits a cell from +0x254. A frame without statistics of its own (every second one of a fast video,
mk_isplean.py) gets the last matrix moved on by the last change, so that it doesn't look like a scene that has just stopped.

boot-arg: lv_aematrix=0: no matrix, as before.

usage: python mk_aematrix.py XNU_TREE (after mk_ltm.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''static void
isp_tone(bool front)
{
''', '''/* lavender (mk_aematrix.py): the mean levels (green above black, x 32) of 16 x 16 parts of the picture */
#define AEM_N           16
static uint32_t s_aem_sum[AEM_N * AEM_N], s_aem_n[AEM_N * AEM_N];
static uint16_t s_aem[2][AEM_N * AEM_N];        /* the last one, the one before */
static bool s_aem_new;                          /* for the frame whose metadata comes next */
static int32_t s_aem_on = -1;

static void
isp_aem(bool own)
{
	if (s_aem_on < 0) {
		s_aem_on = 1;
		PE_parse_boot_argn("lv_aematrix", &s_aem_on, sizeof(s_aem_on));
	}
	for (uint32_t i = 0; i < AEM_N * AEM_N; i++) {
		const int32_t l = s_aem[0][i];
		const int32_t v = own ? (int32_t)(s_aem_sum[i] * 32ull / (s_aem_n[i] ? s_aem_n[i] : 1)) : 2 * l - s_aem[1][i];
		s_aem[1][i] = (uint16_t)l;
		s_aem[0][i] = (uint16_t)(v < 0 ? 0 : v > 0xffff ? 0xffff : v);
	}
	s_aem_new = s_aem_on != 0;
}

static void
isp_tone(bool front)
{
''')

sub('''	bzero(s_tone_n, sizeof(s_tone_n));
	for (uint32_t ry''', '''	bzero(s_tone_n, sizeof(s_tone_n));
	bzero(s_aem_sum, sizeof(s_aem_sum));    /* (mk_aematrix.py) */
	bzero(s_aem_n, sizeof(s_aem_n));
	for (uint32_t ry''')
sub('''		uint32_t tn = (rx0 * 16 + rw / 2) / rw,''', '''		const uint32_t my = MIN((ry - ry0) * AEM_N / rhu, AEM_N - 1) * AEM_N;   /* (mk_aematrix.py) */
		uint32_t mx = 0, mn = rwu / AEM_N;
		uint32_t tn = (rx0 * 16 + rw / 2) / rw,''')
sub('''			tonen[tn]++;
''', '''			tonen[tn]++;
			if (rx - rx0 >= mn && mx < AEM_N - 1) { /* (mk_aematrix.py) */
				mx++;
				mn = (mx + 1) * rwu / AEM_N;
			}
			s_aem_sum[my + mx] += (uint32_t)(G > 64 ? G - 64 : 0);
			s_aem_n[my + mx]++;
''')
sub('''	isp_tone(front != 0);
''', '''	isp_tone(front != 0);
	isp_aem(true);
''')
sub('''	if (!s_vfe_lazy) {
''', '''	if (s_vfe_lazy) {
		isp_aem(false);
	}
	if (!s_vfe_lazy) {
''') if s.count('	if (!s_vfe_lazy) {\n') == 1 else sys.exit('lazy: %d' % s.count('	if (!s_vfe_lazy) {\n'))
sub('''			isp_put16(b, len, 0x24c, 0x100);        /* exposure bias 0 */
''', '''			isp_put16(b, len, 0x24c, 0x100);        /* exposure bias 0 */
			if (s_aem_new) {                        /* (mk_aematrix.py) */
				s_aem_new = false;
				b[0x250] = b[0x251] = AEM_N;
				isp_put16(b, len, 0x252, 1);
				memcpy(b + 0x254, s_aem[0], sizeof(s_aem[0]));
			}
''')
open(p, 'w', newline='\n').write(s)
