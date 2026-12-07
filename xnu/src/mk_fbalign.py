"""lavender: DisplayPipePlaneBaseAlignment as a dictionary, so video plays (patch 1303).

Every video (an mp4 in Safari, YouTube) killed mediaserverd: NSInvalidArgumentException
"-[__NSCFNumber objectForKey:]". With OBJC_PRINT_EXCEPTION_THROW the throw was in VideoToolbox
FigGetAlignmentForIOSurfaceOutputToDisplayService (from MediaToolbox
FPSupport_CopyDestinationPixelBufferAttributesWithIOSurfaceSupport). It reads two display properties
from the AppleCLCD service (IORegistryEntrySearchCFProperty) and looks a key up in each:
- DisplayPipePlaneBaseAlignment: a dictionary, PlaneBaseAlignmentLinear = the number;
- DisplayPipeStrideRequirements: a dictionary, StrideLinearHorizontal = the number.
A missing property gives 64 for both. AppleCLCD published DisplayPipePlaneBaseAlignment as a plain
number (64), so CFDictionaryGetValue went to an NSNumber and threw. QuartzCore
(CA::WindowServer copy_display_property) reads the same dictionary, but checks the type first, so it
ignored the number; now it gets the 64 as well.

Now the property is {PlaneBaseAlignmentLinear = N}. Boot-arg lv_fb_planealign (default 64; 0 = no
property: VideoToolbox's default 64, QuartzCore's own default).

usage: python mk_fbalign.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


F = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'

patch(F, '''	setProperty("DisplayPipePlaneBaseAlignment", 64ULL, 32);''', '''	uint32_t planealign = 64;                /* lavender (mk_fbalign.py): a dictionary, as VideoToolbox reads it */
	(void)PE_parse_boot_argn("lv_fb_planealign", &planealign, sizeof(planealign));
	if (planealign != 0) {
		OSDictionary *align = OSDictionary::withCapacity(1);
		OSNumber *linear = OSNumber::withNumber(planealign, 32);
		if (align != NULL && linear != NULL) {
			align->setObject("PlaneBaseAlignmentLinear", linear);
			setProperty("DisplayPipePlaneBaseAlignment", align);
		}
		OSSafeReleaseNULL(linear);
		OSSafeReleaseNULL(align);
	}''')
print('ok')
