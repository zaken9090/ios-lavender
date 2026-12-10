r"""lavender: a group's side texture goes when the group's texture goes (eagl.c).

Seen by the user (2026-12-10): the phone "glitches badly", then hangs, after some swipes from the home screen to
the Today view. Measured: every swipe there and back left about 150 MB more GPU buffer memory with backboardd
(kernel line LVGB: 3.4 GB made, 0.8 GB let go in three minutes), until the wired memory was 2.9 of 3.4 GB.

patch_groupside.py keeps a vibrant layer's coverage beside its group in a texture of ours, "the side", one per
texture name of CoreAnimation's, of the framebuffer's size - and never gave it back: when CoreAnimation deleted
the group's texture the side stayed, and every other texture name that was a group once got one more. The Today
view's widgets are such groups, made anew at every swipe.

Now my_glDeleteTextures() deletes the side with its group.

usage: python patch_sidefree.py EAGL_C   (after patch_groupside.py in userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
old = '''		group_forget(e, textures[i]);
		if (memo_on) {
'''
new = '''		group_forget(e, textures[i]);
		if (e->groups != NULL && textures[i] < GROUP_TEXTURES && e->groups[textures[i]].side != 0) {
			/* lavender (patch_sidefree.py): the coverage kept beside this group goes with it */
			glDeleteTextures(1, &e->groups[textures[i]].side);
			e->groups[textures[i]].side = 0;
			e->groups[textures[i]].side_w = e->groups[textures[i]].side_h = 0;
			e->groups[textures[i]].side_laid = 0;
		}
		if (memo_on) {
'''
assert s.count(old) == 1, s.count(old)
s = s.replace(old, new)
open(path, 'w', newline='\n').write(s)
print('ok')
