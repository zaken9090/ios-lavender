# Mixed granule: Gold on 16 KiB, Silver on 4 KiB, at the same time (design, 2026-11-29)

Status (2026-11-30): phases A-D implemented (xnu 1206-1215, sections 11-14); the mixed kernel with 7 daemons on
Silver is the default build. Sections 0-10 are the original design. Evidence paths are relative to the CI tree of a 16K
build, `ci/bt-46232953770/xnu` (xnu-8796.141.3 + ios-topaz + our series; built with `PLATFORM=MacOSX`,
`-DARM_LARGE_MEMORY=1`, `-DARM64_BOARD_CONFIG_SWEET`, DEVELOPMENT - read from `build/` compile flags).
Points marked **[unverified]** are reasoning, not measured.

## 0. Result in short

- Only one direction is always possible: a 16 KiB mapping can always be written as four 4 KiB entries, a 4 KiB
  mapping cannot always be written as part of a 16 KiB one. So the kernel stays a **16K kernel** (today's
  default build: VM, pmap bookkeeping, PV lists, drivers all 16K), Gold walks the normal 16K tables, and the
  Silver cores walk **derived 4 KiB "shadow" tables** that the pmap keeps in step.
- User space sees 16 KiB pages on every core (vm_map page shift, commpage, code signing unchanged): from the
  software side it is "all 16K as on the iPhone"; only Silver's hardware walks 4K entries.
- Recommended design (section 6): one shadow engine used for (1) a complete, eagerly kept 4K mirror of the
  kernel's TTBR1 tables and (2) per-user-pmap 4K shadows for TTBR0, filled lazily by translation faults on a
  Silver core and kept in step by a hook in the pmap's few PTE-write primitives. TLB flushes for shadowed
  pmaps step by 4 KiB. TCR/TTBR are chosen per core in `start.s` from `ID_AA64MMFR0_EL1.TGran16`.
- First milestone that proves it without Silver at all: a 16K AMP build where **one Gold core runs in 4K mode**
  on the kernel mirror (Gold supports both granules) and runs kernel threads only (section 7, phases A-B).
- Size: ~1500-2000 new lines (new `pmap_shadow.c`, ~25 hook sites in pmap.c, start.s, sleh.c, sched_clutch.c).

## 1. Hardware facts used

| fact | source |
|---|---|
| Silver (MPIDR 0x0-0x3, A53 class) `ID_AA64MMFR0_EL1` = 0x1122: TGran16 = 0 (no 16K), TGran4 = 0 (4K yes), PARange 40 bit | HARDWARE.md:97 |
| Gold (MPIDR 0x100-0x103, A73 class) = 0x101122: TGran16 = 1 (16K yes), 4K yes | HARDWARE.md:98 |
| `TCR_EL1`, `TTBR0/1_EL1`, `MAIR_EL1` are per core; TG0/TG1/T0SZ/T1SZ are independent fields | Arm ARM (architectural) |
| No hardware AF/DBM update (ARMv8.0): hardware never writes PTEs, so a shadow never has bits to copy back | Arm ARM; XNU emulates ref/mod (`arm_fast_fault`, sleh.c:1492-1496) |
| No range TLBI (ARMv8.4) on either core: SWEET does not define `__ARM_RANGE_TLBI__` (H13.h:82 does) | pexpert/pexpert/arm64/SWEET.h |
| ASIDs 8 bit in this build (`ARM_ASID_SHIFT (8)`), virtualised by `sw_asid` | osfmk/arm/pmap/pmap.h:71-76 |

Architectural points the design relies on (**[unverified] on SDM660**, to be proven in phase B):
- a broadcast `TLBI VA*E1IS` carries VA[55:12] (4 KiB units) whatever the sender's granule, and the receiver drops
  every entry translating that VA; so a 16K-stride flush from Gold drops only one of Silver's four 4K entries;
- different TG1 per cluster is permitted (TCR per PE) but unusual (Linux never does it).

## 1b. Q1 - what XNU already has for more than one page-table geometry

Compile time (one global granule):
- `__ARM_16K_PG__` -> `ARM_PGSHIFT 14/12` (osfmk/arm64/proc_reg.h:1157-1160) and all native `ARM_TT_L*` macros
  (proc_reg.h:1290-1340), `ARM_PTE_HINT_ENTRIES 128/16` (proc_reg.h:1646-1653).
- TCR granule fields: `TCR_TG0_GRANULE_SIZE`, `TCR_TG1_GRANULE_SIZE` from `__ARM_16K_PG__` (proc_reg.h:830-834,
  864-868); `T0SZ_BOOT`/`T1SZ_BOOT` (proc_reg.h:947-974: 16K without subpage L1 -> 17; 4K -> 25).
- Kernel `PAGE_SHIFT` = `ARM_PGSHIFT` when `KERNEL_PRIVATE && __ARM_16K_PG__` (osfmk/mach/arm/vm_param.h:66-70);
  without `__ARM_16K_PG__` it is the runtime `PAGE_SHIFT_CONST`, set to 16K above 1 GB RAM
  (osfmk/arm/arm_init.c:396-411) -> runtime `PAGE_RATIO` 4 (pmap.h:262). That is what TOPAZ_4K uses today:
  4K hardware PTEs, 16K VM pages, `write_pte_fast` writes 4 PTEs per VM page (pmap.c:611-645).
- `sysreg_restore.tcr_el1 = TCR_EL1_BOOT` is one global loaded by every core in `common_start`
  (osfmk/arm64/cpu.c:114-115, start.s:755-758).

Run time (per pmap), upstream:
- `struct page_table_attr` with two instances `pmap_pt_attr_4k` / `pmap_pt_attr_16k` (pmap.c:221-265);
  `native_pt_attr` picks one at compile time (pmap.c:267-271). Both are always compiled.
- `pmap_get_pt_attr(pmap)` reads `pmap->pmap_pt_attr` only with `ARM_PARAMETERIZED_PMAP`; otherwise it is the
  constant `native_pt_attr` (pmap_pt_geometry.h:151-163). SWEET defines neither `ARM_PARAMETERIZED_PMAP` nor
  `__ARM_MIXED_PAGE_SIZE__`; H13 (M1) does: `#define ARM_PARAMETERIZED_PMAP 1`, `#define __ARM_MIXED_PAGE_SIZE__ 1`
  (pexpert/pexpert/arm64/H13.h:79-80).
- With `__ARM_MIXED_PAGE_SIZE__` ("primarily meant to support running 4KB page processes on a 16KB page kernel",
  proc_reg.h:366-392):
  - `PMAP_CREATE_FORCE_4K_PAGES` -> `p->pmap_pt_attr = &pmap_pt_attr_4k` (pmap.c:2919-2923, vm/pmap.h:698-702);
  - TCR per pmap: `pta_tcr_value` = `TCR_EL1_4KB`/`TCR_EL1_16KB`, set in `pmap_switch_user_ttb` when it differs
    (pmap.c:7570-7574). Note the two values differ **only in TG0**: `TCR_EL1_4KB (TCR_EL1_BASE | (T1SZ_BOOT << ...)
    | (TCR_TG0_GRANULE_4KB))` (proc_reg.h:1007-1008); TG1 stays the compile-time kernel granule;
  - break-before-make + commpage TLB flush on a page-size change, using range TLBI
    (`flush_core_tlb_allrange_async(rtlbi_param)`, pmap.c:4444-4505) - not available on A53/A73;
  - a second commpage pmap `commpage_pmap_4k` (pmap.c:10928-10945, chosen in `pmap_insert_commpage_internal`,
    pmap.c:11013-11028: "requires a 16KB default kernel page size");
  - separate shared regions per page size, nested pmap created 4K (vm_shared_region.c:763-788, `sr_page_shift`
    :843-845);
  - up to four 4K page tables in one 16K page (`PT_INDEX_MAX (ARM_PGBYTES / 4096)`, pmap_data.h:791-799);
  - VM side: a 4K task gets `vm_map_set_page_shift(map, FOURK_PAGE_SHIFT)` (bsd/kern/mach_loader.c:519-524),
    spawn flag `_POSIX_SPAWN_FORCE_4K_PAGES` only for `XNU_TARGET_OS_OSX` (mach_loader.c:491-498) - true here.

What works for a 4K **user** pmap on a 16K kernel: everything above, i.e. macOS's 4K processes (Rosetta, 4K
testing). The task then sees 4 KiB VM pages.

What is missing for a 4K **kernel** view (TTBR1) next to a 16K one - upstream never does this:
- TG1 and T1SZ are compile-time constants inside every TCR value (proc_reg.h:991-1008);
- `kernel_pmap` has one `tte`/`ttep` (= `cpu_ttep`, pmap.c:2131-2132); `cpu_ttep` is one global loaded into TTBR1
  by every warm-started core (start.s:833-837); the bootstrap V=P table used to turn the MMU on is 16K format
  (`adrp x25, bootstrap_pagetables`, start.s:363/549, used at :769-772);
- no per-CPU notion of granule anywhere (pmap_cpu_data has `commpage_page_shift` only under MIXED, pmap.h:190);
- TLB flush loops step by the pmap's page size (`start += (pmap_page_size / 4096)`, tlb.h:96-130, 167-238).

## 2. Q2 - kernel address space (TTBR1) and what a 4K mirror must follow

How TTBR1 is built (16K build, `ARM_LARGE_MEMORY`: kernel VA from -2 TiB, T1SZ 17, MakeInc.def:335-338):
1. `start_first_cpu`: bootstrap V=P (TTBR0) and KVA (TTBR1) tables from `bootstrap_pagetables`, L2 blocks
   (start.s:660-700).
2. `arm_vm_init` (arm_vm_init.c:1893-2460): `cpu_tte = alloc_ptpage(TRUE)` root (:2031-2033); `init_ptpages` for
   the kernelcache + static range and the physmap (:2050, :2058); `arm_vm_prot_init` maps kernel segments with
   L2 blocks / L3 pages and contiguous hints (`ptmp |= ARM_PTE_HINT`, :1058); low globals L3 (:2180-2186);
   `arm_vm_physmap_init` (:2224); TTBR1 switched (`set_mmu_ttb_alternate(cpu_ttep ...)`, :2225); after
   `pmap_bootstrap` the early I/O L3 tables and the CPU-window L3 tables are pre-allocated with PTDs
   (`pmap_init_pte_page(kernel_pmap, ptp, va_l2, 3, TRUE)`, :2384, :2447). The non-large layout pre-populates
   L2 tables up to `VM_MAX_KERNEL_ADDRESS` (:2204), the large layout the heap L1s (:2410-2412).
3. `machine_lockdown` -> `arm_vm_prot_finalize` (machine_routines.c:513-515) clears PTEs directly
   (`*pte = ARM_PTE_EMPTY`, arm_vm_init.c:1663-1690) and calls `ml_static_mfree`. Runs after `PE_init_iokit`
   (startup.c:688-760), i.e. possibly after secondary cores started.

How kernel mappings change at run time (every path, by store primitive):

| primitive | functions (pmap.c unless noted) |
|---|---|
| `write_pte_fast` / `write_pte` / `write_pte_strong` (pmap.c:611-683) | `pmap_map_bd_with_options` 1839, `pmap_map_bd` 1888, `pmap_map_high_window_bd` 1968, `pmap_remove_range_options` 4037/4097, `pmap_page_protect_options_with_flush_range` 4755-4945, `pmap_protect_options_internal` 5378, `arm_force_fast_fault_with_flush_range` 7813/7859, `arm_clear_fast_fault` 8093/8143, `pmap_map_cpu_windows_copy_internal` 8514, `pmap_unmap_cpu_windows_copy_internal` 8556, `pmap_unnest_options_internal` 9785, `pmap_update_cache_attributes_locked` 10685-10734, `pmap_update_tt3e` 10796, `pmap_cpu_data_array_init` (pmap_data.c:4111/4196), PPL-only xPRR 1446/1549 |
| `os_atomic_cmpxchgv(pte_p, ...)` | `pmap_enter_pte` 5613 (all `pmap_enter*`: kmem, zalloc, `ml_io_map`, IOKit) |
| direct TTE stores | `pmap_expand` 6789, `pmap_tte_remove` 3692, `pmap_nest_internal` 9534, `pmap_unnest_options_internal` 9852, `pmap_insert_commpage_internal` 11092, `pmap_unmap_commpage` 11150 |
| direct stores outside pmap | `ml_static_protect` (machine_routines.c:1721-1754), `arm_vm_prot_finalize` (arm_vm_init.c:1663-1690), `arm_vm_init` static setup (~15 sites, before any mirror exists), kasan (not built) |

Count: ~25 functions / ~45 store sites, funnelled through **6 primitives** (3 `write_pte*`, 1 cmpxchg, TTE
stores, out-of-pmap static stores). Kernel L3 tables are never freed (`pmap_tte_deallocate` only for
`PMAP_TYPE_USER`, pmap.c:4256), and "kernel page tables may not have PTDs" (pmap.c:4244-4246: static tables
from `alloc_ptpage`).

TLB maintenance is central: every region flush goes through `flush_mmu_tlb_region_asid_async` (pmap.c:10001-10045,
via `PMAP_UPDATE_TLBS`, pmap.c:565-568); above 256 pages it is a full ASID / full flush (pmap.c:9997, :10014-10024).
Local flushes only in `pmap_switch_internal` (shared region / ASID, pmap.c:4470-4510).

What a 4K-format TTBR1 set must mirror: the whole root (physmap L2 blocks -> 16 x 2 MiB blocks each; kernel text /
data L3 pages -> 4 entries each; heap L3 tables; I/O; CPU windows; low globals; the early-console alias) plus a
4K V=P table for turning the MMU on. It must see every store above, and every VA flush for kernel_pmap must step by
4 KiB.

## 3. Q3 - user address spaces: options

| | (a) shadow 4K tables per user pmap | (b) 4K pmaps (MIXED_PAGE_SIZE) for tasks allowed on Silver | (c) Silver runs kernel threads only |
|---|---|---|---|
| what | 16K primary for Gold + 4K shadow for Silver, same ASID | enable `ARM_PARAMETERIZED_PMAP` + `__ARM_MIXED_PAGE_SIZE__`; chosen tasks created with `PMAP_CREATE_FORCE_4K_PAGES`; only those threads may run on E | no user pmap ever active on Silver |
| user-visible page | 16K (unchanged) | **4K** for those tasks (vm_map shift 12) | 16K |
| TLB shootdowns | broadcast TLBI already reaches Silver; stride 4K for shadowed pmaps (4x TLBIs) | 4K pmaps flushed at 4K stride naturally; nothing else changes | kernel flushes at 4K stride only |
| ASIDs | one ASID per pmap, both tables; TLBs are per core, `sw_asid` per CPU unchanged | unchanged | n/a |
| contiguous hint | strip in the shadow (or recompute 16-entry groups) | native | strip in kernel mirror |
| COW / ref-mod | faults on Silver go to `arm_fast_fault`/`vm_fault` on the primary; hook updates shadow | native | n/a |
| shared cache (`pmap_nest`) | nested pmap gets a shadow; user shadow L2 entries point at the nested shadow's L3 slices (32 MiB twig = 16 x 2 MiB) | a second 4K shared region + 4K nested pmap (upstream code) | n/a |
| Gold cost | hook per PTE write of shadowed pmaps; nothing for others | Gold must switch TG0 when it runs a 4K task (TCR write + BBM + commpage flush, which upstream does with range TLBI - must be rewritten as local full flush) | none |
| other risks | memory: shadow leaf = 4x primary for the 2 MiB slices that Silver touched | iOS 16 userland never ran with 4 KiB VM pages; the shared cache is signed in 16K units (`cd->pageSize` 14 had to be allowed for TOPAZ_4K, ubc_subr.c:375-379; CS checking disabled, :5928-5935, vm_shared_region.c:813-816); Rosetta-only code path | kernel threads doing `vm_map_switch` (copyinmap/copyoutmap vm_kern.c:3929-4030, vm_map_read/write_user vm_map.c:11043/18992, backtrace.c:423) on Silver |
| benefit | any thread may use Silver (iPhone-like) | only selected daemons | kernel_task load only (compressor, pageout, zone gc, thread calls) |
| work | largest (but same engine as the kernel mirror) | medium, mostly upstream code, user-space risk | smallest |

All three need the kernel TTBR1 mirror and per-core TCR/TTBR selection; (c) is a subset of (a).
(b) is rejected as the main line (user-visible 4K, CS, Gold TG0 switching); kept as fallback.
"Inverse" design (4K primary = TOPAZ_4K, derived 16K tables for Gold) rejected: a 16K derived entry exists only if
4 consecutive 4K entries map one aligned 16K physical page with equal attributes, which `pmap_map_bd` / I/O
mappings / 4K page tables do not guarantee; and Gold would run the derived side on every hot path.

## 4. Q4 - switching per core

| item | today | mixed |
|---|---|---|
| TCR at CPU start | `ldr x1, [x0, SR_RESTORE_TCR_EL1]` for all cores (start.s:755-758) | read `ID_AA64MMFR0_EL1[23:20]`; 0 -> new `SR_RESTORE_TCR_EL1_4K` (TG0 = 4K, TG1 = 4K (`TCR_TG1_GRANULE_4KB` = 2<<30), same T0SZ/T1SZ 17, IPS, TBI, SH/cache attrs) |
| TCR updates later | `arm_set_kernel_tbi` / `arm_set_user_tbi` call `set_tcr` and store `sysreg_restore.tcr_el1` (arm_vm_init.c:1731-1762) | update both stored values; only the running (Gold boot) core is written |
| TTBR0 for MMU-on | 16K `bootstrap_pagetables` V=P (start.s:769-772) | 4K-only cores: a 4K V=P table (L0 -> L1 with 1 GiB blocks over RAM; 2 pages, built in C, cleaned to PoC like `cpu_ttep`, cpu.c:934) |
| TTBR1 on warm start | `cpu_ttep` (start.s:833-837) | 4K cores: `cpu_ttep_4k` (kernel mirror root) |
| MAIR | global constants (start.s:777-795) | unchanged (same AttrIndx in both formats) |
| exception vectors | `VBAR_EL1` = KVA of `ExceptionVectorsBase` (start.s:848-855) | unchanged; reached through the mirror |
| LowResetVectorBase / `sweet_secondary_entry` | MMU off, CPU data by MPIDR (start.s:110-200, 290-330) | unchanged |
| TTBR0 for user pmaps | `set_mmu_ttb(pmap->ttep | asid)` (pmap.c:7577-7580) | 4K cores: `pmap->shadow_ttep | asid` |
| ASID allocation | per pmap, `cpu_sw_asids[]` per CPU (pmap.c:4413-4440) | unchanged; one ASID covers both tables |
| per-CPU data assuming the global size | `cpu_nested_pmap*` (pmap_switch_user_ttb, pmap.c:7556-7567), CPU copy windows (VA only), `commpage_page_shift` (MIXED only) | add `pmap_cpu_data.tt_4k` (set from MMFR0, or forced by boot-arg for the Gold test); nested-region flush logic works per CPU as is (no range TLBI here: `flush_core_tlb_async`, pmap.c:4494) |
| faults | AF level used only for the L3 hint (sleh.c:1492-1496) | shadow leaves are L3 too; 4K cores try a shadow fill before `vm_fault` |

The kernel VA layout can stay as is: a 4K granule with T1SZ 17 walks 4 levels (L0 [46:39]) over the -2 TiB
layout. Optional later: iPhone layout for both (compact VA + `__ARM64_PMAP_SUBPAGE_L1__`, apple_arm64_common.h:43,
16K L1 index mask 3 bits, proc_reg.h:1209-1214) gives 3-level walks on Silver, but changes Gold's known-good
config (same edits TOPAZ_4K made: MakeInc.def:342-348, vm_param.h:136, zalloc.c:163-164, vm_compressor.c:814-815).

## 5. Facts that make the shadow approach cheap

- PTE-to-descriptor is O(1): `ptep_get_ptd()` via the PV head (pmap_data.h:923-935), `pt_desc_t` has `pmap`,
  `va[]`, `ptd_info` (pmap_data.h:858-895) - room for one shadow pointer.
- Kernel tables never freed; user leaf tables freed only via `pmap_tte_deallocate` (one place).
- PV lists, refcounts, ledgers, wiring stay on the primary; the shadow is derived and never authoritative.
- All region TLB flushes pass one function (pmap.c:10001).
- Edge already has the gate functions our 1205 patch hooks: `sched_edge_steal_thread`,
  `sched_edge_migration_check`, `sched_edge_thread_eligible_for_pset` (patch 1205; upstream
  sched_clutch.c:4892-4901), and hard cluster binding (`thread_bind_cluster_type`, sched_prim.c:8664-8700).

## 6. Recommended design

Build flag `TOPAZ_MIXED=1`: `__ARM_16K_PG__` (as the 16K build) + `__ARM_AMP__` + `MAX_CPU_CLUSTERS 2`
(what 0141 does only for TOPAZ_4K, SWEET.h:38-48, board_config.h:105-109). Our AMP / Silver patches (1202 Silver
clock, 1203, 1205, the ADT `--all8` / cluster-type of tools/adtcpus.py, shim CPU_OFF of ABL's boot core) are
re-gated from `TOPAZ_4K` to an "AMP" condition; the 4K-only ones (1200 console, ubc_subr, SWEET_UPAGE,
shared-region CS, commpage leaf alignment) stay `TOPAZ_4K` only. No `ARM_PARAMETERIZED_PMAP`, no MIXED.

### 6.1 Shadow structure (new `osfmk/arm/pmap/pmap_shadow.c`)
- Geometry of the shadow = upstream `pmap_pt_attr_4k` with T0SZ/T1SZ 17 -> root L0 (`(T0SZ_BOOT - 16) / 9` = 0,
  pmap.c:223): L0 (512 GiB) -> L1 (1 GiB) -> L2 (2 MiB) -> L3 (4 KiB).
- Per primary 16K L3 table (2048 PTEs, 32 MiB): array of 16 slice pointers, one 4K L3 table per 2 MiB (NULL = not
  built). Stored in `pt_desc_t` (new field). Static kernel L3 tables without PTD: a small side table keyed by table
  PA, built once.
- Per shadowed pmap: `shadow_tte` / `shadow_ttep` (4K L0 root), upper tables allocated on demand;
  `shadow_used` set-once flag (set when a 4K core first activates the pmap).
- Shadow tables come from 16K pmap pages cut into four 4 KiB tables (own free list).
- Derivation of one primary leaf `p` into entries k = 0..3: invalid/compressed -> 0; valid -> `p` with output
  address + k*4 KiB, `ARM_PTE_HINT` cleared (later: 16-entry hint where uniform). Primary L2 block (32 MiB) -> 16
  shadow L2 blocks (2 MiB).

### 6.2 Keeping it in step
- Hook `shadow_sync(ptep)` at the end of `write_pte_fast` (covers all `write_pte*` users) and after a successful
  cmpxchg in `pmap_enter_pte`: find slice via PTD; if absent, return; else under a striped spinlock keyed by the
  primary table PA re-read `*ptep` and write the 4 derived entries. Re-reading under the lock makes concurrent
  writers converge (the last syncer writes f(latest)). Runs before the caller's `FLUSH_PTE_STRONG` + TLBI, so
  break-before-make order is kept.
- TTE-level hooks: `pmap_expand` (kernel_pmap: allocate + link 16 slices eagerly; user: nothing),
  `pmap_tte_remove`/`pmap_tte_deallocate` (clear 16 shadow L2 entries, free slices; the caller's flush covers it),
  `pmap_nest_internal`/`pmap_unnest_options_internal` and `pmap_insert_commpage_internal`/`pmap_unmap_commpage`
  (clear shadow L2 entries in range; lazy fill re-links to the nested / commpage shadow).
- Static paths: `shadow_resync_range(kernel_pmap, va, len)` after `ml_static_protect`, `ml_static_mfree`,
  `arm_vm_prot_finalize`.
- Kernel mirror built once, single-CPU, at the end of `arm_vm_init` (after `pmap_bootstrap`, preemption off):
  full walk of `cpu_tte`. From then on only hooks.
- TLB: in `flush_mmu_tlb_region_asid_async`, if mixed is on and (`pmap == kernel_pmap` or `pmap->shadow_used`),
  use 4 KiB as the step and count TLBIs (not 16K pages) against the 256 threshold. Full / ASID flushes unchanged.
  The flag is read after the hook, under the same stripe lock ordering as the fill, so a fill that races an update
  either sees the new PTE or forces the 4K stride.

### 6.3 Lazy user fill (sleh)
On a `tt_4k` core, an EL0/EL1 translation fault on a user VA first calls `pmap_shadow_fill(map->pmap, va)`
(before `arm_fast_fault` / `vm_fault`, sleh.c:1480-1500): walk the primary (or the nested / commpage pmap for
those ranges); if the primary leaf is valid, allocate the missing shadow tables (may wait, outside locks), fill the
whole 2 MiB slice under the stripe lock, `dmb ishst`, link the shadow L2 entry, return and retry. Primary invalid ->
normal path. AF / permission faults go to `arm_fast_fault` as today. A kernel-VA translation fault on a 4K core
tries one repair fill and logs it (counts missed hooks instead of crashing); primary invalid -> existing panic.

### 6.4 Scheduling gate
`mix_thread_ok_on_4k(thread)`: phase B/C: `thread->map->pmap == kernel_pmap`; phase D: plus pmaps allowed by
policy; phase E: all (lazy shadows make every pmap Silver-capable; shadow root allocated in `pmap_create_options`,
4 KiB per process). Checked in the three Edge functions 1205 already touches and in `sched_edge_choose_processor`
**[unverified: full list of Edge enqueue points to be audited]**. Until phase E, `vm_map_switch` on a 4K core to a
non-allowed pmap first hard-binds the thread to P (`thread_bind_cluster_type(.., 'P', false)` blocks and resumes on
P), unbinds on the switch back; `backtrace.c:423` returns no user frames there.

### 6.5 Per-core switch
`start.s common_start`: `mrs ID_AA64MMFR0_EL1`, TGran16 == 0 (or CPU in the `lv_mix_4k_cpus` mask, read from a
cleaned global) -> TCR from `SR_RESTORE_TCR_EL1_4K`, TTBR0 = 4K V=P, TTBR1 = `cpu_ttep_4k`; else today's path.
`pmap_switch_user_ttb`: 4K core -> `set_mmu_ttb(shadow_ttep | asid)`, set `shadow_used`.

### 6.6 Boot-args (tunables, defaults = today's behaviour)
`lv_mix` (0 off, 1 build + maintain mirror only, 2 use it), `lv_mix_4k_cpus` (mask of cores forced to 4K mode, for
the Gold test), `lv_mix_verify` (seconds between full mirror/shadow compares, 0 off), `lv_mix_tlbi` (1 = every
flush of a shadowed pmap becomes ASID / full flush: separates stride bugs from mirror bugs), `lv_mix_e` (0 kernel
threads only, 1 allowlist `lv_mix_tasks=`, 2 all), `lv_mix_hint` (shadow contiguous hint).

## 7. Phased plan and phone tests

Observation is the USB kernel log and the screen; a crash freezes the phone, so every step is behind boot-args with
default off, each stage logs before it acts, and the Silver start keeps the early-console bands (sweet_early marks)
before and after the MMU is turned on.

| phase | what | done when | test on the phone |
|---|---|---|---|
| A | `TOPAZ_MIXED` build, 4 Gold only (`cpus=4`); kernel mirror built + hooks + verifier, nobody uses it (`lv_mix=1`) | verifier reports 0 mismatches over boot, lockdown, tour; overhead measured | log `LVMIX build: tables N, slices M, KB K`; `LVMIX verify: ptes X bad 0` every `lv_mix_verify` s; bench vs series A (late.py, settings / home fps): expect within noise |
| B | ADT: Gold cpus 4-6 = P cluster, Gold cpu 7 = E cluster; `lv_mix_4k_cpus=0x80`: cpu 7 starts in 4K mode on the mirror, kernel threads only | cpu 7 runs kernel threads for hours, 0 repairs, 0 verifier errors | per-CPU line `LVMIX cpu7 tcr .. ttbr1 .. gran 4K`; `AT S1E1R` self-check on cpu 7 for random kernel VAs vs software walk (`LVMIX at: n bad 0`); LVSTAT shows load on cpu 7; memory pressure (apps, compressor); then `lv_mix_tlbi=1` vs 0 |
| C | Silver as E (S2 ADT / PSCI / clock 1747 MHz), 4K by MMFR0; kernel threads only | same as B on 8 cores | S2 bench table: compare with series A (16K 4 Gold) and B-E (4K 8 cores) |
| D | lazy user shadows; `lv_mix_e=1` allowlist (dasd, biomed, coreduetd, contextstored, duetexpertd, analyticsd, mobileassetd ...) | daemons run on Silver, verifier clean for shadowed pmaps | `LVMIX sh pid/name fills slices KB`; LVSTAT per process / CPU; tour 3 rounds; late %, fps |
| E | `lv_mix_e=2`: every task may use Silver, placement by Edge + 1203 / 1205 rules | iPhone-like placement, Gold 16K | full bench series (three boots each) vs A and E rows of CORES.md |
| F (later) | tuning: shadow contiguous hint, prefill on `pmap_enter` for `shadow_used` pmaps, compact VA (3-level Silver walks), TLBI batching | | Silver TLB refill counter (1204 LVT line) per cluster |

Smallest proof: phase B (no Silver hardware involved: proves mirror, hooks, TLBI stride, per-core TCR/TTBR,
start path, scheduler gate on known-good A73s).

## 8. Files and functions to change

| file | change |
|---|---|
| makedefs/MakeInc.def | `TOPAZ_MIXED` (keep `ARM_LARGE_MEMORY` and link address of the 16K build) |
| pexpert/pexpert/arm64/SWEET.h, board_config.h | `__ARM_AMP__`, `MAX_CPU_CLUSTERS 2` with 16K |
| osfmk/arm64/proc_reg.h | `TCR_EL1_BOOT_4K` (TG0 4K, TG1 4K) |
| osfmk/arm/cpu_data_internal.h, osfmk/arm64/cpu.c, genassym.c | `sysreg_restore.tcr_el1_4k`, `cpu_ttep_4k`, `bootstrap_vp_4k_ttep`, mask; PoC clean next to cpu.c:933-934 |
| osfmk/arm64/start.s | `common_start`: MMFR0 test, TCR / TTBR0 / TTBR1 selection (around :755-837) |
| osfmk/arm64/arm_vm_init.c | `arm_set_kernel_tbi`, `arm_set_user_tbi` (both TCRs); call mirror build after `pmap_bootstrap` (:2343); resync in `arm_vm_prot_finalize` |
| osfmk/arm64/machine_routines.c | resync in `ml_static_protect`, `ml_static_mfree` |
| osfmk/arm/pmap/pmap_shadow.c (new), osfmk/conf/files.arm64 | build, sync, fill, resync, verify, allocator |
| osfmk/arm/pmap/pmap.c | `write_pte_fast`, `pmap_enter_pte`, `pmap_expand`, `pmap_tte_remove`, `pmap_tte_deallocate`, `pmap_nest_internal`, `pmap_unnest_options_internal`, `pmap_insert_commpage_internal`, `pmap_unmap_commpage`, `pmap_create_options`, `pmap_destroy`, `pmap_switch_user_ttb`, `flush_mmu_tlb_region_asid_async`, `pmap_bootstrap`, commpage pmap shadow |
| osfmk/arm/pmap/pmap.h, pmap_data.h, pmap_data.c | pmap fields, `pmap_cpu_data.tt_4k`, `pt_desc_t` shadow pointer, free on PTD release |
| osfmk/arm64/sleh.c | fill before `arm_fast_fault` / `vm_fault` on 4K cores; kernel-VA repair |
| osfmk/kern/sched_clutch.c | gate in the Edge functions (see 6.4) |
| osfmk/vm/vm_map.c, osfmk/kern/backtrace.c | `vm_map_switch` guard (phases B-D) |
| tools/adtcpus.py | phase B layout (one Gold core as E cluster) |

## 9. Risks

1. A missed PTE write path -> Silver uses a stale translation -> silent memory corruption (worst case). Mitigations:
   hooks in the 6 primitives instead of 45 sites, verifier, `AT` self-check, kernel-VA repair counter,
   `lv_mix_tlbi=1`.
2. Cross-granule TLBI semantics / A53 walking tables written by A73 on this SoC **[unverified]** - phase B covers the
   TLBI part on A73 in 4K mode, phase C the A53 part.
3. Hook / fill races (cmpxchg path is lock-free between writers) - striped lock + re-read; to be reviewed with
   `arm_fast_fault` and `pmap_enter_pte` retry loops.
4. Gold overhead: one PTD lookup per PTE write while mixed is on, 4x TLBIs for kernel_pmap and `shadow_used` pmaps,
   more full flushes above the threshold (threshold now counts 4K steps). Expected small, measured in phase A.
5. Memory: kernel mirror ~4x kernel leaf tables (a few MB); user shadows only for 2 MiB slices Silver touched
   **[estimate, unmeasured]**; tens of MB in the worst case of phase E.
6. Edge enqueue paths not covered by the gate -> a 16K-only pmap on Silver: guarded in phases B-D by a check in
   `pmap_switch_user_ttb` (panic with a clear message in DEVELOPMENT); harmless from phase E on (lazy shadows).
7. Silver started before `machine_lockdown` -> static changes after the mirror build: covered by resync calls; the
   verifier confirms.
8. Contiguous hint and L2 blocks: shadow strips hints (correct, slightly lower Silver TLB reach).
9. Silver deep idle / resume (if ever enabled) goes through the same `start.s` path - must keep the selection there.

## 10. Assumptions / not checked

- The full set of Edge functions that can put a thread on a cluster was not audited (only the three 1205 hooks and
  `thread_eligible_for_pset` are known).
- `SweetCPU` start order relative to `machine_lockdown` was not measured (startup.c only shows `PE_init_iokit`
  before lockdown).
- Patches 1200-1205 were read for their gating only; their exact `TOPAZ_4K` blocks need re-gating case by case.
- Overhead and memory numbers are estimates; phase A gives the first real numbers.

## 11. Phase A on the phone (2026-11-30, xnu 1206, kernel run-46316090149, 16K, 4 Gold)

- `lv_mix=1`: `LVMIX build: tables 32, slices 512, KB 3168, us 6158`; verifier every 10 s through boot, bench and
  tour: `bad 0 missing 0` (up to 50k ptes, 58 tables, 4.8 MB). No cost: slow home 44.6 / 44.8 with it, 44.5 without.
- **Why it matters more now:** with UBWC + glmemo the home screen is CPU-bound, and the granule shows. Same
  userland 46309069722, slow home: 16K four Gold **44.5-44.8 fps** (mx0, mx1, mx2) against 4K four Gold 33.9 (g4k)
  and 4K eight cores 32.7-34.1 (md1, q2a, q2b). On 4K neither the CPU (top core ~73 %) nor the GPU (~66 %) is
  full: the frame waits on something else (TLB walks / mappings). Settings 60 either way; tour on 16K clean (t16m).

## 12. Phase B on the phone (2026-11-30, xnu 1207-1208, kernel run-46321898963, TOPAZ_MIXED)

ADT `tools/adtcpus.py IN OUT --mix-b` (cpu3 = MPIDR 0x103 as E cluster), boot-args `cpus=4 lv_mix=2
lv_mix_4k_cpus=0x8 lv_mix_verify=10`.
- mb1 (`lv_mix_tlbi=1`): `LVMIX cpu3 starts on the 4 KiB mirror: tcr 0x22a5112511`, `cpu=3 came alive`,
  `LVMIX cpu3 ... gran 4K`; through boot + bench: verify `bad 0 missing 0` (46k ptes), `LVMIX at` on cpu3 `bad 0`
  (24-35 VAs a pass), `repairs 0 net 0 kfail 0`, moves 9-12. Slow home 44.6 fps (as 16K four Gold). cpu3 load ~0 %
  with the default kernel-thread preference (lv_mix_kpref=1: DF/UT/BG kernel threads only).
- mb2 (`lv_mix_tlbi=0 lv_mix_kpref=2`): all checks clean again (50k ptes, at bad 0, net 0); cpu3 6-9 % busy, but
  slow home 28.8 fps: kernel threads that the UI path waits on were sent to cpu3. kpref=2 is not a setting to use.
- Phase B is proven for correctness (mirror, hooks, 4K TLB stride, cold 4K start, gate, AT self-check). Next:
  phase C (the Silver cores themselves as the 4K E cluster, kernel threads only), then D (user shadows).

## 13. Phase C on the phone (2026-11-30, xnu 1210, kernel run-46388204216, TOPAZ_MIXED)

ADT `tools/adtcpus.py shim/out/lavender-full-bt.adt shim/out/lavender-full-bt-mixc.adt --silver` (= the `-8c` copy:
Gold 0x100-0x103 = P cluster 0, Silver 0x0-0x3 = E cluster 1), boot-args `cpus=8 lv_mix=2 lv_mix_verify=10`
(xnu 1210: every E-cluster CPU starts on the 4 KiB mirror, `lv_mix_4k_cpus` not needed; `lv_mix_e4k=0` = mask only).
Userland 46361913628.
- All four A53s cold-start in 4 KiB mode: `LVMIX cpu4..7 ... gran 4K`, `LV SILVER: L 72 -> 91 (1747 MHz)`.
- mc1-mc6: verify `bad 0 missing 0` (up to 53k ptes), `LVMIX at` on cpu4-7 `bad 0` every pass, `repairs 0 net 0
  kfail 0`, moves 5-18.
- Slow / fast home, Settings (fps): kpref=1 (default) mc3 45.0 / 42.6, mc4 42.7 / 45.0 (mc1 37.5 / 35.7: one low
  run, not repeated); kpref=0 mc2 43.6 / 36.2, mc5 41.6 / 45.3; kpref=2 mc6 43.6 / 49.1; Settings 60 in all.
  16K four Gold default (gwc): 43.6. Within noise: the Silver cores neither cost nor give fps with kernel threads only.
- Silver load (LVM line, `| silver a b c d`): 0 % with kpref 0 / 1; kpref=2 cpu4-7 about 8 / 3 / 1 / 0 %.
- The kpref=2 hang (mc7, st2): found with the new stall watchdog (xnu 1211, `lv_stall=N`: CPU records from timer
  ticks + log tail to pstore RAM 0xA03F0000, restart into fastboot; silent panics take the same way). It was a
  panic, "Kernel data abort" in topaz_modem_thread on cpu5: the modem thread read the Q6SS registers after the Q6
  had started; that read ends with a bus error, which an A73 takes as an asynchronous SError (lv_serror recorded
  "SError x2" in every boot) and an A53 as a synchronous abort. xnu 1212 drops those reads (now "SError: none"
  on every boot, Gold too).
- st4: a Silver CPU started in 16 KiB mode after the 10 s mirror wait ran out (cpu0 busy printing a dump) and never
  came alive (SweetCPU panic). xnu 1213: E CPUs wait for the mirror as long as it takes.
- Final kernel run-46403893761 (1210-1213): mc8 (kpref=1) slow home 41.9 / fast 44.9, Settings 60, all checks clean;
  mc9 (kpref=2, app-open script x3) clean (verify bad 0, net 0, repairs 0), switcher cards right; st5 / st6 the same.
- Phase C is done for correctness. No fps gain while only kernel threads may use Silver: that comes with phase D
  (user daemons on Silver through lazy shadows).

## 14. Phase D on the phone (2026-11-30, xnu 1214, kernel run-46423350425, TOPAZ_MIXED)

xnu 1214 (xnu/src/mk_mixuser.py): `lv_mix_e=1` gives processes named in `lv_mix_tasks` (default: 25 background
daemons, kept in the kernel because boot-args are limited to 608 bytes) a lazily filled 4 KiB shadow of their user
tables at exec; their threads may run on the Silver cores. Same slots as the kernel mirror (one per primary L3 table,
so the shared cache's nested tables and the commpage are shared by every shadow); slices made on a 4 KiB CPU's
translation fault (sleh, EL0 and copyio); kept in step by the PTE hooks (pmap_enter's cmpxchg and the software wired
bit now too), pmap_tte_remove / pmap_unnest / commpage unmap (the whole span of the entry), slices freed with the
table (full TLB flush); TTBR0 = shadow root with the pmap's ASID; 4 KiB TLB steps for shadowed and nested pmaps;
scheduler gate opened for shadowed pmaps, `lv_mix_epref` (1: E preferred below default priority, 2: any, 0: never).
Verify line `LVMIX user: shadows .. slots .. slices .. links .. fills .. bad ..`.

Correctness (all with lv_stall=20): md1 found the unhooked wired bit (bad 105, harmless: software bit); me2 found a
real one: pmap_trim removes a 32 MiB entry with a one-page range, the shadow kept 15 links to freed slices - fixed by
clearing the entry's whole span. After that mf1 / mf2 / me1 / mw2 (25 daemons, app-open script x3): bad 0 in every
verify, broken 0, no stall; 24 shadows, ~400 slots, 2400 slices, 60k fills in one app-open run.

Speed (slow home right after boot, fast home later, Settings 60 in all):
| run | setting | slow home | fast home |
|---|---|---|---|
| ab1 / ab3 / ab5 | lv_mix_e=0 | 42.5 / 41.6 / 44.7 (42.9) | 30.0 / 42.8 / 44.7 |
| ab2 / ab4 / ab6 | e=1, 25 daemons, E at any priority | 38.4 / 37.9 / 38.8 (38.4) | 43.9 / 41.5 / 44.1 |
| aq1 / aq2 / aq3 | e=1, E below default priority | 34.3 / 38.3 / 39.1 | 33.6 / 34.4 / 34.3 |
| ap1 / ap2 | e=1, epref=0 (Edge still puts them on E: Silver 24-28 %) | 40.6 / 39.7 | 44.5 / 35.0 |
| an1 / an2 | e=1, only nehelper (mechanism on, Silver ~4 %) | 42.3 / 42.4 | 35.2 / 44.7 |
App-open script: mw2 (25 daemons) 31 long frames / 362 late, mw3 (e=0) 18 / 162 (but mc9, phase C, also had 36 / 405).

- The mechanism costs nothing (an1 / an2 = e=0). The loss comes from the work on Silver: the busy-after-boot
  daemons on 1.7 GHz A53s make the UI on Gold wait (backboardd got ~60 % of its CPU time in ab2 with Gold not full).
- **Default stays lv_mix_e=0** (phase C: kernel threads only). Phase D is there for later work (steady-state power,
  a smaller list, daemons moved after boot) behind the boot-arg.

### 14.1 Which daemons (lv_mix_tset, kernel run-46428901700)

`lv_mix_tset` = bit mask over the 25 names of lv_mix_tasks (0 = all; boot-args are too short for name lists).
Bits 0-6 = dasd, biomed, coreduetd, contextstored, duetexpertd, analyticsd, mobileassetd; 7-24 = the other 18.

| run | set | slow home | Silver load (sum of 4 cores) |
|---|---|---|---|
| bs1 / bs3 | 0x7F (7 daemons) | 44.2 / 41.8 | 57 / 52 % |
| bs2 / bs4 | 0x1FFFF80 (18 daemons) | 42.5 / 40.9 | 80 / 69 % |
| ab2 / ab4 / ab6 | all 25 | 38.4 / 37.9 / 38.8 | - / 112 / 154 % |

No single daemon is the cause: either half alone is as e=0 (42.9); all 25 together cost ~10 %. Silver is not full
then (112-154 % of 400 %) and the GPU's memory wait is the same (~385 cycles), so it is waiting, not bandwidth.
App-open script x3 (glpace), same kernel: e=0 ao1 / ao3: long frames 27 / 41, late 566 / 514 of 25590 / 22728
frames; 0x7F ao2 / ao4: 27 / 18, late 539 / 449 of 21309 / 24275 (verify bad 0, 7 shadows). Within noise, maybe
slightly better. Recommended set if phase D is used: `lv_mix_e=1 lv_mix_tset=0x7F`. Default build stays the 16K
kernel on 4 Gold: the mixed build gives no measurable fps gain over it.

## 15. Default build (2026-11-30 evening, xnu 1215, kernel run-46448661143 + userland 46361913628)

No mixed boot-args needed: ADT shim/out/lavender-full-bt.adt (8 cores), cpus=8. df1: lv_mix 2, cpu4-7 alive in
4 KiB mode, 7 shadows (dasd, mobileassetd, contextstored, biomed, coreduetd, analyticsd, duetexpertd), user verify
bad 0; slow home 39.4 / fast 44.1 fps, Settings 60. df2 app-open script x3: long frames 17, late 163 of 17678
frames, verify bad 0. One kernel-mirror verify pass in df1 reported bad 1 (heap VA), the next 27 passes bad 0
(a write in flight longer than the 50 us recheck).
Rule for more daemons on Silver: only when Gold is short of CPU for work the UI does not wait on; one at a time,
measured (lv_mix_tset bits).

## 16. Overflow to Silver for every process (2026-12-04, xnu 1248-1251, kernel run-47224404631)

Why: in the first minute after boot the four Gold cores are 100 % busy while Silver idles (sum ~25 %); widget
extensions (LockScreenPeople, PhotosReliveWidget, ScreenTimeWidget) do not get through dyld in the ~8 s before
"extension check-in timeout" kills them (2-5 kills a boot).

What (defaults, all boot-args):
- `lv_mix_auto=1`: every process gets a 4 KiB shadow at exec ("auto"; ~520 made in a boot, ~230 alive, verify bad 0).
- An auto process never prefers E. Its threads pass the scheduler gate for a 4 KiB CPU (Edge's migration at enqueue,
  steal, staying there) only in the default / utility / background buckets and only while the P cluster's load
  average for the thread's bucket is at least `lv_mix_load` (24.8 fixed point, default 256 = one thread queued or
  running at that bucket or above per Gold core; 0 = never).
- Never on Silver: processes in `lv_mix_noauto` (default backboardd,SpringBoard: no shadow) and the foreground
  application (task role; `lv_mix_fg=1` lets it overflow).
- The seven listed daemons (lv_mix_tasks / lv_mix_tset) are as before. Line `LVMIX auto: N auto shadows made, onto E
  allowed A, refused R`.

Measured (userland 47124598751):
| what | no overflow (lv_mix_auto=0) | overflow (default) |
|---|---|---|
| kills for check-in timeout, 80 s after boot, three boots | 3 / 2 / 5 (ka) | 0 / 0 / 0 (kg, 1250), 0 / 0 / 0 (kz, 1251) |
| bench right after boot: slow home, Gold CPU | 56.6 fps, 369 %, 71 C (se0) | 57.7 fps, 267 %, 69 C (sh1) |
| app-open script 120 s after boot: backboardd late frames | 138 (ao_f0) | 140 (ao_f1, 1248) |
| Silver load in the boot minute | sum ~25 % | 70-88 % a core |

Tried on the way:
- Every process listed (`lv_mix_tasks=* lv_mix_tset=0`: utility / background prefer Silver): no kills, slow home
  59.4 fps at 221 % Gold CPU, 63 C (se1). Not measured further; the candidate for the next step (with an energy model).
- 1249, "a thread that has waited lv_mix_starve ms for a Gold core is taken by an idle Silver core": 0-1 kill a boot
  (kb-kd, kf), nothing on top of the load overflow (4-5 thousand takes against 400 thousand placements): removed by 1251.
- A trap in the measurement: the app-open script run in the first minute shows ~500 late frames (animations at
  ~30 fps, GPU 54-74 % in those seconds) whenever the widgets are alive and ~140 when they were killed - with or
  without Silver (ao_h3 133 with one kill, ao_h4 497 with none, same boot-args). It is the work of live widgets in the
  first minutes, not Silver placement; judge placement by kills and by the script 120 s after boot.

## 17. Shadow memory budget and an energy model (2026-12-04, xnu 1252-1255, kernel run-47238882182)

"Every background thread prefers Silver" (`lv_mix_tasks=* lv_mix_tset=0`, xb) against the overflow (xa), 1251:
| what | xa (overflow) | xb (all background prefers Silver) |
|---|---|---|
| kills, three boots | 0 / 0 / 0 | 0 / 0 / 0 |
| first bench, late frames in smooth seconds | 5.6 / 7.6 % | 3.6 / 5.3 % |
| battery current in the bench | 491 / 563 mA | 574 / 602 mA |
| Silver load | 38-76 % | 89-107 % |
| app-open 120 s after boot, backboardd late | 168 | 133 |
| shadow pool | fine | ran out (pool 0, verify bad 1 missing 1) |
xb is a little smoother and costs ~60 mA more; it also showed that user shadow slices (1248) had no upper bound
(~48 MB at the peak).

1254 - budget: user slices are counted (`lv_mix_uslices`, default 4096 = 16 MB) and a fill never takes the last
`lv_mix_ureserve` (64) pool pages. Over the budget, or with the pool at its reserve and the pool at its page cap, the
mirror thread trims: under the upper lock (a generation counter makes racing fills retry) it clears every shadow L2,
flushes the TLB, frees all user slices and asks for a resync; they fill again on demand. Line `LVMIX trim: N trims,
slices freed F, user slices now U (budget B), pages P of C`. Phone (run-47238882182): 11 trims in a bench boot,
759 slices after, verify bad 0, kills 0 in six boots.

1252-1253 - measurements: `lv:burn FIRST COUNT MS [MODE]` runs bound kernel threads, `lv:silver L` sets the Silver
PLL; tools/emodel.py turns the battery current against idle (signed: with the charger at its limit extra load is
less charge, 1:1) into power per busy core. Four cores, mode 0:
| Gold MHz | 1113 | 1401 | 1747 | 1958 | 2150 |
|---|---|---|---|---|---|
| mW a core | 177 | 210 | 326 | 443 | 581 |

| Silver MHz | 1114 | 1402 | 1747 |
|---|---|---|---|
| mW a core | 98 | 135 | 161 |
Work per clock on these loops is ~1.0-1.08 Gold / Silver (latency-bound; the pointer walk is DDR-bound on both), so
the model takes 1.3 (`lv_em_ipc=130`; the DT says 1.6 for real code). Work per mJ: Silver ~1200, Gold ~700 at the low
clocks, ~400 at the top.

1255 - the model (sched_clutch.c `lv_em_prefers_e`, all boot-args): a utility / background thread (`lv_em=2` adds
default) of an auto process, not boosted, not foreground, prefers Silver when its CPU share times the Gold capacity
fits in `lv_em_fit` % (80) of a Silver core, the E cluster's load average for its bucket is below `lv_em_eload`
(192) and energy per unit of work on Silver is at most `lv_em_margin` % (100) of Gold's at the clocks now. The 1248
overflow stays for the rest. Line `LVMIX em: to E Y, no fit F, E busy B, dearer D`.

Measured, same kernel, `lv_em=1` (ea) against `lv_em=0` (e0), userland 47124598751:
| what | ea | e0 |
|---|---|---|
| kills, three boots | 0 / 0 / 0 | 0 / 0 / 0 |
| bench current, average (two boots) | 401 / 451 mA | 449 / 478 mA |
| Gold load sum in the bench | 154 / 169 % | 168 / 181 % |
| bench late frames, smooth seconds | 4.7-5.1 % | 4.1-5.1 % |
| app-open 120 s after boot, backboardd late | 136 | 173 |
Counters in a bench boot: to E ~100 thousand, E busy ~550 thousand, no fit 0, dearer 0 - the E room test decides;
Silver at 1747 MHz is always cheaper than Gold at 2208. Default: `lv_em=1`.


## 18. Slots are given back (2026-12-20, xnu 1545, kernel run-50557921223)

The hash had a slot for every primary L3 table ever mirrored, user tables included, and at most half of its 16384 could be taken.
A freed user table gave its slices back but not its slot. After 8192 of them a new kernel table was not mirrored either: a kernel
thread on a Silver core that touched such memory took the same translation fault for ever (`miss` and `kfail` in the tens of
thousands, kernel_task 100-200 %), and in the end nothing moved. With mediaserverd killed and started again every 12 s that took
ten minutes; the user met it on opening the camera.

Now the hash has chains, a freed user table's slot goes to a free list, and the last 1024 slots are the kernel's alone.
Readers still take no lock: a slot keeps its link until it is used again, and a counter (`lvm_hseq`) that moves before that sends a
reader that found nothing round once more.

| the same 12 minutes (home, locks, long sleep, camera four times) | before (fza) | 1545 (fzb) |
|---|---|---|
| slots taken at the end | 8192, full | 2378 (6146 given back) |
| kernel tables not mirrored (`miss`) | 94225 | 0 |
| kernel_task at the end | 197-212 % | 3-4 % |
| the phone | dead | fine |

Log line: `LVMIX slots: N of 16384 taken, M ever, K given back`.
