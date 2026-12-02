/* lavender METAL-PLAN stage 3: offline SPIR-V (Iridium output of a metallib) -> NIR -> ir3 for Adreno 512.
 * usage: spv2ir3 file.spv entry v|f [-p] [-o out.nir]   (-p prints the final NIR; IR3_SHADER_DEBUG=disasm for the code;
 *        -o writes the NIR after our lowering, before ir3_finalize_nir, for the run-time cache: nir_serialize)
 * build: userland/metal/spv2ir3/build.sh (against a configured Mesa 25.0.x build tree)
 * Lowering for a5xx (no global memory): a 64-bit "device pointer" is (buffer slot << 32 | offset);
 * load/store_global become load/store_ssbo(slot, offset). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "compiler/spirv/nir_spirv.h"
#include "compiler/nir/nir.h"
#include "compiler/nir/nir_builder.h"
#include "compiler/nir/nir_serialize.h"
#include "util/blob.h"
#include "compiler/glsl_types.h"
#include "ir3/ir3_compiler.h"
#include "ir3/ir3_nir.h"
#include "ir3/ir3_shader.h"
#include "common/freedreno_dev_info.h"

static bool
lower_res(nir_builder *b, nir_intrinsic_instr *in, void *data)
{
   switch (in->intrinsic) {
   case nir_intrinsic_vulkan_resource_index: {
      b->cursor = nir_before_instr(&in->instr);
      /* per stage (Iridium: set 0 vertex, 1 fragment) binding 0 is the UBO of buffer pointers -> constbuf 1 */
      unsigned flat = nir_intrinsic_binding(in) + 1;
      nir_def *idx = nir_iadd_imm(b, in->src[0].ssa, flat);
      nir_def *v = nir_vec2(b, idx, nir_imm_int(b, 0));
      nir_def_replace(&in->def, v);
      return true;
   }
   case nir_intrinsic_load_vulkan_descriptor:
      nir_def_replace(&in->def, in->src[0].ssa);
      return true;
   case nir_intrinsic_load_global:
   case nir_intrinsic_load_global_constant: {
      b->cursor = nir_before_instr(&in->instr);
      nir_def *a = in->src[0].ssa;
      nir_def *slot = nir_unpack_64_2x32_split_y(b, a);
      nir_def *off = nir_unpack_64_2x32_split_x(b, a);
      nir_def *v = nir_load_ssbo(b, in->def.num_components, in->def.bit_size, slot, off,
                                 .align_mul = nir_intrinsic_align_mul(in),
                                 .align_offset = nir_intrinsic_align_offset(in),
                                 .access = nir_intrinsic_access(in));
      nir_def_replace(&in->def, v);
      return true;
   }
   case nir_intrinsic_store_global: {
      b->cursor = nir_before_instr(&in->instr);
      nir_def *a = in->src[1].ssa;
      nir_store_ssbo(b, in->src[0].ssa, nir_unpack_64_2x32_split_y(b, a), nir_unpack_64_2x32_split_x(b, a),
                     .write_mask = nir_intrinsic_write_mask(in),
                     .align_mul = nir_intrinsic_align_mul(in),
                     .align_offset = nir_intrinsic_align_offset(in),
                     .access = nir_intrinsic_access(in));
      nir_instr_remove(&in->instr);
      return true;
   }
   default:
      return false;
   }
}

/* a5xx has no 16-bit varyings (ldlv/bary half dst fails validation): pass them as 32-bit */
static bool
widen_io(nir_builder *b, nir_intrinsic_instr *in, void *data)
{
   gl_shader_stage st = b->shader->info.stage;
   if ((in->intrinsic == nir_intrinsic_load_input || in->intrinsic == nir_intrinsic_load_interpolated_input) &&
       st == MESA_SHADER_FRAGMENT && in->def.bit_size == 16) {
      nir_alu_type t = nir_intrinsic_dest_type(in);
      in->def.bit_size = 32;
      nir_intrinsic_set_dest_type(in, nir_alu_type_get_base_type(t) | 32);
      b->cursor = nir_after_instr(&in->instr);
      nir_def *n = nir_alu_type_get_base_type(t) == nir_type_float ? nir_f2f16(b, &in->def) : nir_u2u16(b, &in->def);
      nir_def_rewrite_uses_after(&in->def, n, n->parent_instr);
      return true;
   }
   if (in->intrinsic == nir_intrinsic_store_output && st == MESA_SHADER_VERTEX && in->src[0].ssa->bit_size == 16) {
      nir_alu_type t = nir_intrinsic_src_type(in);
      b->cursor = nir_before_instr(&in->instr);
      nir_def *w = nir_alu_type_get_base_type(t) == nir_type_float ? nir_f2f32(b, in->src[0].ssa)
                 : nir_alu_type_get_base_type(t) == nir_type_int ? nir_i2i32(b, in->src[0].ssa) : nir_u2u32(b, in->src[0].ssa);
      nir_src_rewrite(&in->src[0], w);
      nir_intrinsic_set_src_type(in, nir_alu_type_get_base_type(t) | 32);
      return true;
   }
   return false;
}

/* a5xx ldgb/ldib have no 16-bit form: SSBO loads in 32-bit words */
static nir_mem_access_size_align
mem32(nir_intrinsic_op intrin, uint8_t bytes, uint8_t bit_size, uint32_t align, uint32_t align_offset,
      bool offset_is_const, enum gl_access_qualifier access, const void *cb_data)
{
   if (intrin == nir_intrinsic_load_ssbo || intrin == nir_intrinsic_load_ubo)
      return (nir_mem_access_size_align){ .num_components = MAX2(1, MIN2(bytes / 4, 4)), .bit_size = 32,
                                          .align = 4, .shift = nir_mem_access_shift_method_scalar };
   return (nir_mem_access_size_align){ .num_components = MAX2(1, MIN2(bytes / (bit_size / 8), 4)),
                                       .bit_size = bit_size, .align = bit_size / 8,
                                       .shift = nir_mem_access_shift_method_scalar };
}

static int
tsize(const struct glsl_type *t, bool bindless)
{
   return glsl_count_attribute_slots(t, false);
}

int
main(int argc, char **argv)
{
   if (argc < 4) {
      fprintf(stderr, "usage: %s file.spv entry v|f [-p]\n", argv[0]);
      return 2;
   }
   bool print = false;
   const char *out = NULL;
   for (int i = 4; i < argc; i++) {
      if (!strcmp(argv[i], "-p"))
         print = true;
      else if (!strcmp(argv[i], "-o") && i + 1 < argc)
         out = argv[++i];
   }
   FILE *f = fopen(argv[1], "rb");
   if (!f) { perror(argv[1]); return 2; }
   fseek(f, 0, SEEK_END);
   long n = ftell(f);
   fseek(f, 0, SEEK_SET);
   uint32_t *words = malloc(n);
   if (fread(words, 1, n, f) != (size_t)n) return 2;
   fclose(f);
   gl_shader_stage stage = argv[3][0] == 'v' ? MESA_SHADER_VERTEX : MESA_SHADER_FRAGMENT;

   glsl_type_singleton_init_or_ref();
   struct fd_dev_id id = { .gpu_id = 512 };
   struct ir3_compiler_options copts = { 0 };
   struct ir3_compiler *c = ir3_compiler_create(NULL, &id, fd_dev_info_raw(&id), &copts);
   if (!c) { fprintf(stderr, "no compiler\n"); return 2; }

   const struct spirv_to_nir_options so = {
      .mediump_16bit_alu = true,
      .ubo_addr_format = nir_address_format_32bit_index_offset,
      .ssbo_addr_format = nir_address_format_32bit_index_offset,
      .phys_ssbo_addr_format = nir_address_format_64bit_global,
      .push_const_addr_format = nir_address_format_logical,
      .shared_addr_format = nir_address_format_32bit_offset,
      .global_addr_format = nir_address_format_64bit_global,
   };
   nir_shader *s = spirv_to_nir(words, n / 4, NULL, 0, stage, argv[2], &so, ir3_get_compiler_options(c));
   if (!s) { fprintf(stderr, "FAIL spirv_to_nir\n"); return 1; }
   nir_validate_shader(s, "after spirv_to_nir");
   s->info.num_ubos = 0;
   s->info.num_ssbos = 0;

   NIR_PASS_V(s, nir_lower_variable_initializers, nir_var_function_temp);
   NIR_PASS_V(s, nir_lower_returns);
   NIR_PASS_V(s, nir_inline_functions);
   NIR_PASS_V(s, nir_copy_prop);
   NIR_PASS_V(s, nir_opt_deref);
   nir_remove_non_entrypoints(s);
   NIR_PASS_V(s, nir_lower_variable_initializers, ~0);
   NIR_PASS_V(s, nir_split_var_copies);
   NIR_PASS_V(s, nir_split_per_member_structs);
   NIR_PASS_V(s, nir_lower_global_vars_to_local);
   NIR_PASS_V(s, nir_lower_var_copies);
   NIR_PASS_V(s, nir_lower_vars_to_ssa);
   NIR_PASS_V(s, nir_lower_system_values);
   NIR_PASS_V(s, nir_remove_dead_variables, nir_var_shader_in | nir_var_shader_out | nir_var_function_temp, NULL);

   /* textures/samplers: gallium slot = Iridium's internal binding (texture and sampler slots are separate) */

   unsigned ni = 0, no = 0;
   nir_assign_io_var_locations(s, nir_var_shader_in, &ni, stage);
   nir_assign_io_var_locations(s, nir_var_shader_out, &no, stage);
   s->num_inputs = ni;
   s->num_outputs = no;
   ir3_nir_lower_io_to_temporaries(s);
   NIR_PASS_V(s, nir_lower_io, nir_var_shader_in | nir_var_shader_out, tsize, 0);

   NIR_PASS_V(s, nir_lower_explicit_io, nir_var_mem_push_const, nir_address_format_32bit_offset);
   NIR_PASS_V(s, nir_lower_explicit_io, nir_var_mem_ubo | nir_var_mem_ssbo, nir_address_format_32bit_index_offset);
   NIR_PASS_V(s, nir_lower_explicit_io, nir_var_mem_global, nir_address_format_64bit_global);
   NIR_PASS_V(s, nir_shader_intrinsics_pass, lower_res, nir_metadata_control_flow, NULL);
   NIR_PASS_V(s, nir_shader_intrinsics_pass, widen_io, nir_metadata_control_flow, NULL);
   const nir_lower_mem_access_bit_sizes_options mo = { .callback = mem32, .modes = nir_var_mem_ssbo | nir_var_mem_ubo };
   NIR_PASS_V(s, nir_lower_mem_access_bit_sizes, &mo);
   NIR_PASS_V(s, nir_lower_samplers);
   NIR_PASS_V(s, nir_opt_dce);
   s->info.num_ubos = 16;
   s->info.num_ssbos = 16;
   nir_shader_gather_info(s, nir_shader_get_entrypoint(s));

   if (out) {
      struct blob b;
      blob_init(&b);
      nir_serialize(&b, s, true);
      FILE *o = fopen(out, "wb");
      if (!o || fwrite(b.data, 1, b.size, o) != b.size) { perror(out); return 2; }
      fclose(o);
      blob_finish(&b);
   }

   struct ir3_shader_nir_options no_opts = { 0 };
   ir3_finalize_nir(c, &no_opts, s);
   if (print)
      nir_print_shader(s, stderr);

   struct ir3_shader_options opts = { .api_wavesize = IR3_SINGLE_ONLY, .real_wavesize = IR3_SINGLE_ONLY };
   struct ir3_shader *sh = ir3_shader_from_nir(c, s, &opts, NULL);
   struct ir3_shader_key key = { 0 };
   bool created = false;
   struct ir3_shader_variant *var = ir3_shader_get_variant(sh, &key, false, false, &created);
   if (!var || !var->bin) { fprintf(stderr, "FAIL ir3 %s\n", argv[2]); return 1; }
   printf("OK %s instrs=%u regs=%u half=%u consts=%u\n", argv[2], var->info.instrs_count,
          var->info.max_reg + 1, var->info.max_half_reg + 1, var->constlen);
   return 0;
}
