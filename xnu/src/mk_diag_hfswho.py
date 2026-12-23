"""lavender DIAG (test branch only): who owns the volume's last blocks, where the console log ring was written.

"LV HFS: of the volume's last 1025 blocks ... 1021 are in use" (mk_nodisklog.py, run q22z9): names the owners -
the volume's own files (bitmap, extents, catalog, attributes, startup, journal), every catalog file with an
extent there (path, size), overflow extents and extent-based extended attributes.

usage: python mk_diag_hfswho.py XNU_TREE   (after mk_nodisklog.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new, n in pairs:
        assert s.count(old) == n, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch(tree + '/bsd/sweet_hfs/core/hfs_resize.c', [(
    '''/*
 * Calculate the progress of a file system resize operation.
 */
''',
    '''/* lavender DIAG (mk_diag_hfswho.py): who owns blocks at or above 'limit' */
static u_int32_t lv_who_told, lv_who_blocks;

static int
lv_who_ext(const char *what, u_int32_t id, const HFSPlusExtentDescriptor *e, u_int32_t limit)
{
	int hit = 0;
	for (int i = 0; i < kHFSPlusExtentDensity && e[i].blockCount != 0; i++) {
		if (e[i].startBlock + e[i].blockCount > limit) {
			u_int32_t from = e[i].startBlock > limit ? e[i].startBlock : limit;
			lv_who_blocks += e[i].startBlock + e[i].blockCount - from;
			hit = 1;
			if (lv_who_told++ < 80) {
				printf("LV HFS who: %s id %u extent %d: blocks %u + %u\\n", what, id, i, e[i].startBlock, e[i].blockCount);
			}
		}
	}
	return hit;
}

static void
lv_who_name(char *out, size_t size, const u_int16_t *uni, u_int32_t len)
{
	size_t n = 0;
	for (u_int32_t i = 0; i < len && n + 1 < size; i++) {
		out[n++] = uni[i] >= 0x20 && uni[i] < 0x7f ? (char)uni[i] : '?';
	}
	out[n] = 0;
}

void lv_hfs_who(struct hfsmount *hfsmp, u_int32_t limit);
void
lv_hfs_who(struct hfsmount *hfsmp, u_int32_t limit)
{
	static char path[1024], name[300];
	struct BTreeIterator *it = hfs_malloc_type(struct BTreeIterator);
	struct FSBufferDescriptor bt;
	int op, lf, error;
	u_int32_t seen = 0;

	lv_who_told = lv_who_blocks = 0;
	printf("LV HFS who: blocks from %u of %u; journal start %u size %u\\n", limit, hfsmp->totalBlocks, hfsmp->jnl_start,
	    hfsmp->jnl_size);
	struct { const char *n; struct vnode *vp; } sp[] = {
		{ "the allocation file", hfsmp->hfs_allocation_vp }, { "the extents file", hfsmp->hfs_extents_vp },
		{ "the catalog file", hfsmp->hfs_catalog_vp }, { "the attributes file", hfsmp->hfs_attribute_vp },
		{ "the startup file", hfsmp->hfs_startup_vp },
	};
	for (unsigned i = 0; i < sizeof(sp) / sizeof(sp[0]); i++) {
		if (sp[i].vp != NULL && VTOF(sp[i].vp) != NULL) {
			(void)lv_who_ext(sp[i].n, i, VTOF(sp[i].vp)->ff_extents, limit);
		}
	}

	/* catalog: the first eight extents of each fork */
	struct HFSPlusCatalogFile fr;
	HFSPlusCatalogKey *ck = (HFSPlusCatalogKey *)&it->key;
	bzero(it, sizeof(*it));
	bt.bufferAddress = &fr;
	bt.itemSize = sizeof(fr);
	bt.itemCount = 1;
	for (op = kBTreeFirstRecord;; op = kBTreeNextRecord) {
		lf = hfs_systemfile_lock(hfsmp, SFL_CATALOG, HFS_SHARED_LOCK);
		error = BTIterateRecord(VTOF(hfsmp->hfs_catalog_vp), op, it, &bt, NULL);
		hfs_systemfile_unlock(hfsmp, lf);
		if (error) {
			break;
		}
		if (fr.recordType != kHFSPlusFileRecord) {
			continue;
		}
		seen++;
		int hit = lv_who_ext("file, data fork,", fr.fileID, fr.dataFork.extents, limit);
		hit |= lv_who_ext("file, resource fork,", fr.fileID, fr.resourceFork.extents, limit);
		if (hit && lv_who_told < 80) {
			struct vnode *vp = NULL;
			int len = sizeof(path);
			lv_who_name(name, sizeof(name), ck->nodeName.unicode, ck->nodeName.length);
			path[0] = 0;
			if (hfs_vget(hfsmp, fr.fileID, &vp, 0, 1) == 0) {
				hfs_unlock(VTOC(vp));
				if (vn_getpath(vp, path, &len) != 0) {
					path[0] = 0;
				}
				vnode_put(vp);
			}
			printf("LV HFS who: file id %u '%s' in folder %u, %llu bytes (%u blocks), created %u modified %u: %s\\n",
			    fr.fileID, name, ck->parentID, fr.dataFork.logicalSize, fr.dataFork.totalBlocks, fr.createDate,
			    fr.contentModDate, path);
		}
	}
	printf("LV HFS who: catalog: %u files seen (end %d), %u blocks named so far\\n", seen, error, lv_who_blocks);

	/* overflow extents */
	HFSPlusExtentRecord er;
	HFSPlusExtentKey *ek = (HFSPlusExtentKey *)&it->key;
	bzero(it, sizeof(*it));
	bt.bufferAddress = &er;
	bt.itemSize = sizeof(er);
	bt.itemCount = 1;
	seen = 0;
	for (op = kBTreeFirstRecord;; op = kBTreeNextRecord) {
		lf = hfs_systemfile_lock(hfsmp, SFL_EXTENTS, HFS_SHARED_LOCK);
		error = BTIterateRecord(VTOF(hfsmp->hfs_extents_vp), op, it, &bt, NULL);
		hfs_systemfile_unlock(hfsmp, lf);
		if (error) {
			break;
		}
		seen++;
		if (lv_who_ext(ek->forkType ? "overflow extents (resource fork) of file" : "overflow extents of file", ek->fileID, er,
		    limit) && lv_who_told < 80) {
			struct vnode *vp = NULL;
			int len = sizeof(path);
			path[0] = 0;
			if (hfs_vget(hfsmp, ek->fileID, &vp, 0, 1) == 0) {
				hfs_unlock(VTOC(vp));
				if (vn_getpath(vp, path, &len) != 0) {
					path[0] = 0;
				}
				vnode_put(vp);
			}
			printf("LV HFS who: file id %u (overflow extents from file block %u): %s\\n", ek->fileID, ek->startBlock, path);
		}
	}
	printf("LV HFS who: extents file: %u records seen (end %d), %u blocks named so far\\n", seen, error, lv_who_blocks);

	/* extent-based extended attributes */
	if (hfsmp->hfs_attribute_vp != NULL) {
		static HFSPlusAttrRecord ar;
		HFSPlusAttrKey *ak = (HFSPlusAttrKey *)&it->key;
		bzero(it, sizeof(*it));
		bt.bufferAddress = &ar;
		bt.itemSize = sizeof(ar);
		bt.itemCount = 1;
		seen = 0;
		for (op = kBTreeFirstRecord;; op = kBTreeNextRecord) {
			lf = hfs_systemfile_lock(hfsmp, SFL_ATTRIBUTE, HFS_SHARED_LOCK);
			error = BTIterateRecord(VTOF(hfsmp->hfs_attribute_vp), op, it, &bt, NULL);
			hfs_systemfile_unlock(hfsmp, lf);
			if (error) {
				break;
			}
			seen++;
			int hit = 0;
			if (ar.recordType == kHFSPlusAttrForkData) {
				hit = lv_who_ext("attribute data of file", ak->fileID, ar.forkData.theFork.extents, limit);
			} else if (ar.recordType == kHFSPlusAttrExtents) {
				hit = lv_who_ext("attribute overflow extents of file", ak->fileID, ar.overflowExtents.extents, limit);
			}
			if (hit && lv_who_told < 80) {
				lv_who_name(name, sizeof(name), ak->attrName, ak->attrNameLen);
				printf("LV HFS who: attribute '%s' of file id %u\\n", name, ak->fileID);
			}
		}
		printf("LV HFS who: attributes file: %u records seen (end %d)\\n", seen, error);
	}
	printf("LV HFS who: %u blocks above %u have a named owner\\n", lv_who_blocks, limit);
	hfs_free_type(it, struct BTreeIterator);
}

/*
 * Calculate the progress of a file system resize operation.
 */
''', 1),
])

patch(tree + '/bsd/sweet_hfs/core/hfs_vfsops.c', [(
    '''				printf("LV HFS: of the volume's last %u blocks (where the console log ring was written) %u are in "
				    "use (error %d)\\n", n, used, ce);
''',
    '''				printf("LV HFS: of the volume's last %u blocks (where the console log ring was written) %u are in "
				    "use (error %d)\\n", n, used, ce);
				if (used > 1) {
					extern void lv_hfs_who(struct hfsmount *, u_int32_t);
					lv_hfs_who(hfsmp, hfsmp->totalBlocks - n);      /* DIAG mk_diag_hfswho.py */
				}
''', 1),
])
print('mk_diag_hfswho: ok')
