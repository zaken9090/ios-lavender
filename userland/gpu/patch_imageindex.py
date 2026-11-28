"""lavender: image_of() by a hash of the texture name, not a walk of all images (eagl.c, S5).

Profile pg2 / pg4 (2026-11-29, xnu 1180/1181 sweetprof by thread): CoreAnimation's display thread in
backboardd is busy all the time while Settings scrolls and loses the frames; eagl is 12 % of it, and of
eagl drawing() 25 %, my_glBindTexture 8 %, group_draw_begin 6 % - each calls image_of() (inlined), which
walked every image of the context (up to 256; 100+ copied surfaces while Settings scrolls): drawing()
once for the framebuffer's texture and order_before() once for each of 8 bound units, glBindTexture once.
Now each context keeps a 1024-slot open-addressing index (texture name -> image + 1), rebuilt where the
image array changes (image_new, image_forget: the only two places). Same results, fewer cycles.

usage: python patch_imageindex.py EAGL_C   (after patch_pace.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	struct image images[256];
	unsigned image_count;
''', '''	struct image images[256];
	unsigned image_count;
	uint16_t image_index[1024];     /* lavender: texture name -> images[] + 1 (patch_imageindex.py) */
''')
sub('''static struct image *
image_of(struct eagl *e, GLuint texture)
{
	for (unsigned i = 0; i < e->image_count; i++) {
		if (e->images[i].texture == texture) {
			return &e->images[i];
		}
	}
	return NULL;
}
''', '''/* lavender (patch_imageindex.py): the index of images by texture name, built again when images[] changes */
static void
image_index_build(struct eagl *e)
{
	memset(e->image_index, 0, sizeof(e->image_index));
	for (unsigned i = 0; i < e->image_count; i++) {
		unsigned h = (unsigned)(e->images[i].texture * 2654435761u) >> 22;

		while (e->image_index[h] != 0) {
			h = (h + 1) & 1023;
		}
		e->image_index[h] = (uint16_t)(i + 1);
	}
}

static struct image *
image_of(struct eagl *e, GLuint texture)
{
	unsigned h = (unsigned)(texture * 2654435761u) >> 22;

	for (unsigned n = 0; n < 1024; n++) {
		unsigned v = e->image_index[h];

		if (v == 0) {
			return NULL;
		}
		if (e->images[v - 1].texture == texture) {
			return &e->images[v - 1];
		}
		h = (h + 1) & 1023;
	}
	return NULL;
}
''')
sub('''	image->texture = texture;
	image->sub_ok = true;
	image->surface = (IOSurfaceRef)CFRetain(surface);
	return image;
''', '''	image->texture = texture;
	image->sub_ok = true;
	image->surface = (IOSurfaceRef)CFRetain(surface);
	image_index_build(e);                   /* lavender: patch_imageindex.py */
	return image;
''')
sub('''		*image = e->images[--e->image_count];
''', '''		*image = e->images[--e->image_count];
		image_index_build(e);           /* lavender: patch_imageindex.py */
''')
open(path, 'w', newline='\n').write(s)
print('ok')
