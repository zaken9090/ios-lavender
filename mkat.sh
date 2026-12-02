set -e
M=/root/lv-work/ubwc/combined/mesa-25.0.7
rm -rf /tmp/at && mkdir -p /tmp/at/a/src/freedreno/ir3 /tmp/at/b/src/freedreno/ir3
cp $M/src/freedreno/ir3/ir3_a4xx.c /tmp/at/a/src/freedreno/ir3/
cp $M/src/freedreno/ir3/ir3_a4xx.c /tmp/at/b/src/freedreno/ir3/
python3 - <<'PY'
p='/tmp/at/b/src/freedreno/ir3/ir3_a4xx.c'
s=open(p).read()
a='''static struct ir3_instruction *
emit_atomic(struct ir3_builder *b, nir_atomic_op op, struct ir3_instruction *bo,
            struct ir3_instruction *data, struct ir3_instruction *offset,
            struct ir3_instruction *byte_offset)
{
'''
assert s.count(a)==1
b=a.replace('static struct ir3_instruction *\nemit_atomic','''/*
 * lavender: which sources the SSBO/image atomic gets in which slot (LVMetal boot-arg lv_metal_atomic). On the
 * Adreno 512 the upstream order (data, dword offset, 64-bit byte offset) faults: the GPU reads the data register
 * pair as the address (FAR = data | next register << 32). 0 upstream, 1 (byte offset, dword offset, data),
 * 2 (byte offset, data, dword offset).
 */
int ir3_lv_atomic_order = 0;

static struct ir3_instruction *
emit_atomic''')+'''   if (ir3_lv_atomic_order == 1) {
      struct ir3_instruction *d = data;
      data = byte_offset;
      byte_offset = d;
   } else if (ir3_lv_atomic_order == 2) {
      struct ir3_instruction *d = data;
      data = byte_offset;
      byte_offset = offset;
      offset = d;
   }
'''
s=s.replace(a,b)
open(p,'w').write(s)
PY
cd /tmp/at && diff -u a/src/freedreno/ir3/ir3_a4xx.c b/src/freedreno/ir3/ir3_a4xx.c > /tmp/at.patch || true
wc -l /tmp/at.patch
