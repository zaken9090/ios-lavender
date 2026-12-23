/*
 * lavender: the camera's mode dial follows the finger (liblv-camui.dylib; the kernel inserts it into Camera, xnu 1594).
 *
 * iOS 16's Camera changes one mode a swipe. Its dial (CAMModeDial) is a control without a pan: a tap picks the label under
 * the finger, and a swipe anywhere - the viewfinder controller's two swipe recognisers - goes to the next or the previous
 * mode, wherever the finger went. With a mode change of 1-2 s on this phone, crossing the dial took a swipe and a wait for
 * every mode; later iOS versions and other phones scroll the strip.
 *
 * Here a pan recogniser on the dial moves its strip of labels with the finger, shows the label at the centre as the chosen
 * one, and when the finger lifts selects that mode the way the dial's own tap does (-setSelectedMode:animated: and the
 * value-changed action): one mode change for the whole way. Swipes that start on the dial wait for the pan to fail; swipes
 * on the picture, taps on a label and everything else are as before. Not inserted with boot-arg lv_cam_dial=0.
 */
#import <UIKit/UIKit.h>
#import <QuartzCore/QuartzCore.h>
#import <objc/runtime.h>
#import <objc/message.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <math.h>

static SEL sBox, sModes, sItems, sSelected, sNearest, sSelect, sRecentre, sStyle, sVertical, sItemSelect;

static UIView *
dial_box(UIView *dial)
{
	return ((UIView * (*)(id, SEL))objc_msgSend)(dial, sBox);
}

static NSInteger
dial_selected(UIView *dial)
{
	return ((NSInteger (*)(id, SEL))objc_msgSend)(dial, sSelected);
}

/* where the strip's centre is when the label of `mode` is in the dial's middle (the dial's own
 * -_horizontalContainerCenterForMode: answers for the selected label whatever mode it is asked for) */
static CGFloat
dial_centre_for(UIView *dial, NSNumber *mode)
{
	UIView *box = dial_box(dial), *label = ((NSDictionary * (*)(id, SEL))objc_msgSend)(dial, sItems)[mode];
	const CGFloat middle = [box.superview convertPoint:CGPointMake(CGRectGetMidX(dial.bounds), 0) fromView:dial].x;
	return label == nil ? box.center.x : middle + CGRectGetMidX(box.bounds) - label.center.x;
}

/* the mode whose label is under the dial's middle, were the strip `glide` further along */
static NSInteger
dial_mode_at_middle(UIView *dial, CGFloat glide)
{
	UIView *box = dial_box(dial);
	CGPoint p = [box convertPoint:CGPointMake(CGRectGetMidX(dial.bounds), CGRectGetMidY(dial.bounds)) fromView:dial];
	p.x -= glide;
	return ((NSInteger (*)(id, SEL, CGPoint))objc_msgSend)(dial, sNearest, p);
}

@interface LVDialPan : NSObject <UIGestureRecognizerDelegate>
@end

@implementation LVDialPan {
	CGPoint _start;         /* the strip's centre when the finger came down */
	NSInteger _shown;       /* the mode shown as chosen */
}

- (void)show:(NSInteger)mode on:(UIView *)dial
{
	if (mode == _shown) {
		return;
	}
	NSDictionary *items = ((NSDictionary * (*)(id, SEL))objc_msgSend)(dial, sItems);
	((void (*)(id, SEL, BOOL, BOOL))objc_msgSend)(items[@(_shown)], sItemSelect, NO, YES);
	((void (*)(id, SEL, BOOL, BOOL))objc_msgSend)(items[@(mode)], sItemSelect, YES, YES);
	_shown = mode;
}

- (void)pan:(UIPanGestureRecognizer *)g
{
	UIControl *dial = (UIControl *)g.view;
	UIView *box = dial_box(dial);
	NSArray<NSNumber *> *modes = ((NSArray * (*)(id, SEL))objc_msgSend)(dial, sModes);
	if (box == nil || modes.count < 2) {
		return;
	}
	const NSInteger selected = dial_selected(dial);
	switch (g.state) {
	case UIGestureRecognizerStateBegan:
		_start = box.center;
		_shown = selected;
	/* fallthrough */
	case UIGestureRecognizerStateChanged: {
		CGFloat lo = _start.x, hi = _start.x;           /* the strip's centre for the modes at its two ends */
		for (NSNumber *mode in modes) {                 /* (the list is not in the order of the labels) */
			const CGFloat c = dial_centre_for(dial, mode);
			lo = MIN(lo, c);
			hi = MAX(hi, c);
		}
		CGFloat x = _start.x + [g translationInView:dial].x;
		x = x < lo ? lo - (lo - x) / 3 : x > hi ? hi + (x - hi) / 3 : x;        /* past an end: a third of the way */
		[CATransaction begin];
		[CATransaction setDisableActions:YES];
		[box.layer removeAllAnimations];
		box.center = CGPointMake(x, _start.y);
		[CATransaction commit];
		[self show:dial_mode_at_middle(dial, 0) on:dial];
		break;
	}
	case UIGestureRecognizerStateEnded: {
		/* where the strip would glide to in the next 120 ms */
		const NSInteger mode = dial_mode_at_middle(dial, [g velocityInView:dial].x * 0.12);
		if (mode != selected) {
			if (_shown != mode && _shown != selected) {
				NSDictionary *items = ((NSDictionary * (*)(id, SEL))objc_msgSend)(dial, sItems);
				((void (*)(id, SEL, BOOL, BOOL))objc_msgSend)(items[@(_shown)], sItemSelect, NO, YES);
			}
			((void (*)(id, SEL, NSInteger, BOOL))objc_msgSend)(dial, sSelect, mode, YES);
			[dial sendActionsForControlEvents:UIControlEventValueChanged];
			break;
		}
	}
	/* fallthrough */
	default:                /* back where it was, or cancelled */
		[self show:selected on:dial];
		((void (*)(id, SEL, BOOL))objc_msgSend)(dial, sRecentre, YES);
		break;
	}
}

- (BOOL)gestureRecognizerShouldBegin:(UIGestureRecognizer *)g
{
	UIControl *dial = (UIControl *)g.view;
	if (!dial.enabled || ((BOOL (*)(id, SEL, NSInteger))objc_msgSend)([dial class], sVertical,
	    ((NSInteger (*)(id, SEL))objc_msgSend)(dial, sStyle))) {
		return NO;
	}
	const CGPoint v = [(UIPanGestureRecognizer *)g velocityInView:dial];
	return fabs(v.x) > fabs(v.y);
}

/* the controller's swipes to the next and the previous mode wait for this pan */
- (BOOL)gestureRecognizer:(UIGestureRecognizer *)g shouldBeRequiredToFailByGestureRecognizer:(UIGestureRecognizer *)other
{
	return [other isKindOfClass:[UISwipeGestureRecognizer class]];
}

@end

static void
dial_attach(UIView *dial)
{
	static char key;
	if (objc_getAssociatedObject(dial, &key) != nil) {
		return;
	}
	LVDialPan *pan = [LVDialPan new];
	UIPanGestureRecognizer *g = [[UIPanGestureRecognizer alloc] initWithTarget:pan action:@selector(pan:)];
	g.maximumNumberOfTouches = 1;
	g.delegate = pan;
	[dial addGestureRecognizer:g];
	objc_setAssociatedObject(dial, &key, pan, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
	fprintf(stderr, "lv-camui: the mode dial follows the finger\n");
}

static void
dial_hook(int tries)
{
	Class dial = objc_getClass("CAMModeDial"), item = objc_getClass("CAMModeDialItem");
	if (dial == Nil || item == Nil) {
		if (tries > 0) {
			dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 300 * NSEC_PER_MSEC), dispatch_get_main_queue(), ^{
				dial_hook(tries - 1);
			});
		} else {
			fprintf(stderr, "lv-camui: no CAMModeDial in this Camera: the dial is left as it is\n");
		}
		return;
	}
	sBox = sel_registerName("_itemsContainerView");
	sModes = sel_registerName("_modes");
	sItems = sel_registerName("_items");
	sSelected = sel_registerName("selectedMode");
	sNearest = sel_registerName("_nearestCaptureModeForLocation:");
	sSelect = sel_registerName("setSelectedMode:animated:");
	sRecentre = sel_registerName("_updateContainerCenterFromSelectedModeAnimated:");
	sStyle = sel_registerName("layoutStyle");
	sVertical = sel_registerName("wantsVerticalModeDialForLayoutStyle:");
	sItemSelect = sel_registerName("setSelected:animated:");
	const SEL need[] = { sBox, sModes, sItems, sSelected, sNearest, sSelect, sRecentre, sStyle };
	for (unsigned i = 0; i < sizeof(need) / sizeof(need[0]); i++) {
		if (![dial instancesRespondToSelector:need[i]]) {
			fprintf(stderr, "lv-camui: CAMModeDial has no -%s: the dial is left as it is\n", sel_getName(need[i]));
			return;
		}
	}
	if (![dial respondsToSelector:sVertical] || ![item instancesRespondToSelector:sItemSelect] ||
	    ![dial isSubclassOfClass:[UIControl class]]) {
		fprintf(stderr, "lv-camui: CAMModeDial is not what this was written for: the dial is left as it is\n");
		return;
	}
	const SEL layout = @selector(layoutSubviews);
	Method m = class_getInstanceMethod(dial, layout);
	void (*was)(id, SEL) = (void (*)(id, SEL))method_getImplementation(m);
	class_replaceMethod(dial, layout, imp_implementationWithBlock(^(UIView *self) {
		was(self, layout);
		dial_attach(self);
	}), method_getTypeEncoding(m));
	fprintf(stderr, "lv-camui: CAMModeDial hooked\n");
}

__attribute__((constructor)) static void
lv_camui_init(void)
{
	if (strcmp(getprogname(), "Camera") == 0) {
		dial_hook(20);
	}
}
