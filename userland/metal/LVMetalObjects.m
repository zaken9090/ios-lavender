/*
 * lavender: METAL-PLAN stage 1b - the objects an MTLDevice hands out, on the CPU for now.
 *
 * Buffers are plain memory; textures own memory (or an IOSurface's, for CAMetalLayer drawables); a command
 * buffer runs its encoders' work at commit, on the CPU: render passes clear their attachments (loadAction
 * Clear), draws are counted and not drawn (no shaders yet: stage 3), blits copy. Pipeline, sampler and
 * depth-stencil states are placeholders. Every message an object does not implement is written to stderr
 * ("LVMetal: <class> -selector") and answered with nil / 0.
 */
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <IOSurface/IOSurfaceRef.h>
#import <objc/runtime.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#import "LVMetalObjects.h"

/* bytes per pixel of the formats seen so far (4 when not known) */
NSUInteger
lv_bpp(MTLPixelFormat f)
{
	switch (f) {
	case MTLPixelFormatA8Unorm: case MTLPixelFormatR8Unorm: case MTLPixelFormatR8Snorm: case MTLPixelFormatR8Uint:
	case MTLPixelFormatR8Sint: case MTLPixelFormatStencil8:
		return 1;
	case MTLPixelFormatRG8Unorm: case MTLPixelFormatR16Float: case MTLPixelFormatR16Unorm: case MTLPixelFormatR16Uint:
	case MTLPixelFormatB5G6R5Unorm: case MTLPixelFormatDepth16Unorm:
		return 2;
	case MTLPixelFormatRGBA16Float: case MTLPixelFormatRG32Float: case MTLPixelFormatBGRA10_XR:
	case MTLPixelFormatBGRA10_XR_sRGB: case MTLPixelFormatDepth32Float_Stencil8: case MTLPixelFormatRGBA16Unorm:
		return 8;
	case MTLPixelFormatRGBA32Float:
		return 16;
	default:
		return 4;
	}
}


/* block size of a format: 1x1 x lv_bpp for plain ones; PVRTC, EAC/ETC2 and ASTC in blocks (CLKUIMetalAtlas, mta) */
static void
lv_block(MTLPixelFormat f, NSUInteger *bw, NSUInteger *bh, NSUInteger *bb)
{
	static const uint8_t astc[15][2] = { {4,4}, {5,4}, {5,5}, {6,5}, {6,6}, {0,0}, {8,5}, {8,6}, {8,8}, {10,5}, {10,6},
		{10,8}, {10,10}, {12,10}, {12,12} };
	NSUInteger v = (NSUInteger)f;
	*bw = *bh = 1;
	*bb = lv_bpp(f);
	if (v >= 160 && v <= 167) {             /* PVRTC: 2 bpp 8x4, 4 bpp 4x4, 8 bytes */
		*bw = (v == 160 || v == 161 || v == 164 || v == 165) ? 8 : 4;
		*bh = 4;
		*bb = 8;
	} else if (v >= 170 && v <= 183) {      /* EAC / ETC2: 4x4, 8 or 16 bytes */
		*bw = *bh = 4;
		*bb = (v >= 174 && v <= 179) ? 16 : 8;
	} else if ((v >= 186 && v <= 200) || (v >= 204 && v <= 218)) {
		NSUInteger i = v >= 204 ? v - 204 : v - 186;
		if (astc[i][0] != 0) {
			*bw = astc[i][0];
			*bh = astc[i][1];
			*bb = 16;
		}
	}
}

/* ---- the base: device, label, a log of messages not implemented ---- */
@implementation LVObject
- (instancetype)initWithDevice:(id<MTLDevice>)device
{
	if ((self = [super init])) {
		_device = device;
	}
	return self;
}

- (NSMethodSignature *)methodSignatureForSelector:(SEL)sel
{
	NSMethodSignature *s = [super methodSignatureForSelector:sel];
	if (s != nil) {
		return s;
	}
	fprintf(stderr, "LVMetal: %s -%s (not there: nil)\n", object_getClassName(self), sel_getName(sel));
	return [NSMethodSignature signatureWithObjCTypes:"@@:"];
}

- (void)forwardInvocation:(NSInvocation *)inv
{
	id none = nil;
	[inv setReturnValue:&none];
}
@end

/* ---- MTLBuffer ---- */
@implementation LVBuffer
- (instancetype)initWithDevice:(id<MTLDevice>)device length:(NSUInteger)length options:(MTLResourceOptions)options
                         bytes:(const void *)bytes
{
	if ((self = [super initWithDevice:device])) {
		_length = length;
		_resourceOptions = options;
		size_t sz = (length + 16383) & ~(size_t)16383;
		if (posix_memalign(&_mem, 16384, sz ? sz : 16384) != 0) {
			return nil;
		}
		_freeWhenDone = YES;
		memset(_mem, 0, sz ? sz : 16384);
		if (bytes != NULL) {
			memcpy(_mem, bytes, length);
		}
	}
	return self;
}

- (void)dealloc
{
	if (_freeWhenDone) {
		free(_mem);
	}
}

- (void *)contents { return _mem; }
- (NSUInteger)allocatedSize { return _length; }
- (MTLStorageMode)storageMode { return MTLStorageModeShared; }
- (MTLCPUCacheMode)cpuCacheMode { return MTLCPUCacheModeDefaultCache; }
- (MTLHazardTrackingMode)hazardTrackingMode { return MTLHazardTrackingModeTracked; }
- (void)didModifyRange:(NSRange)range { (void)range; }
- (uint64_t)gpuAddress { return (uint64_t)(uintptr_t)_mem; }
- (MTLPurgeableState)setPurgeableState:(MTLPurgeableState)state { (void)state; return MTLPurgeableStateNonVolatile; }
- (BOOL)isAliasable { return NO; }
- (void)makeAliasable { }
- (id<MTLHeap>)heap { return nil; }
- (NSUInteger)heapOffset { return 0; }
@end

/* ---- MTLTexture ---- */
@implementation LVTexture
- (instancetype)initWithDevice:(id<MTLDevice>)device descriptor:(MTLTextureDescriptor *)d iosurface:(IOSurfaceRef)surface
                         plane:(NSUInteger)plane
{
	if ((self = [super initWithDevice:device])) {
		_textureType = d.textureType;
		_pixelFormat = d.pixelFormat;
		_width = d.width;
		_height = d.height;
		_depth = d.depth ? d.depth : 1;
		_mipmapLevelCount = d.mipmapLevelCount ? d.mipmapLevelCount : 1;
		_arrayLength = d.arrayLength ? d.arrayLength : 1;
		_sampleCount = d.sampleCount ? d.sampleCount : 1;
		_usage = d.usage;
		_storageMode = d.storageMode;
		if (surface != NULL) {
			_iosurface = (IOSurfaceRef)CFRetain(surface);
			_slices = 1;
			_rows = d.height;
			_iosurfacePlane = plane;
			_rowBytes = IOSurfaceGetBytesPerRowOfPlane(surface, plane);
			if (_rowBytes == 0) {
				_rowBytes = IOSurfaceGetBytesPerRow(surface);
			}
		} else {
			NSUInteger bw, bh, bb;
			lv_block(_pixelFormat, &bw, &bh, &bb);
			_rowBytes = (((_width + bw - 1) / bw) * bb + 63) & ~(NSUInteger)63;
			_rows = (_height + bh - 1) / bh;
			/* slices: cube faces x array; twice level 0 for the mip chain (levels after the first are not kept yet) */
			NSUInteger faces = (_textureType == MTLTextureTypeCube || _textureType == MTLTextureTypeCubeArray) ? 6 : 1;
			_slices = faces * _arrayLength * _depth;
			size_t sz = 2 * _rowBytes * _rows * _slices;
			_mem = calloc(1, sz ? sz : 64);
			if (_mem == NULL) {
				return nil;
			}
		}
	}
	return self;
}

- (void)dealloc
{
	free(_mem);
	if (_iosurface != NULL) {
		CFRelease(_iosurface);
	}
}

- (uint8_t *)lv_base
{
	if (_iosurface != NULL) {
		return (uint8_t *)IOSurfaceGetBaseAddressOfPlane(_iosurface, _iosurfacePlane) ?: (uint8_t *)IOSurfaceGetBaseAddress(_iosurface);
	}
	return _mem;
}

- (IOSurfaceRef)iosurface { return _iosurface; }
- (NSUInteger)iosurfacePlane { return _iosurfacePlane; }
- (BOOL)isFramebufferOnly { return NO; }
- (BOOL)allowGPUOptimizedContents { return NO; }
- (BOOL)isShareable { return NO; }
- (MTLCPUCacheMode)cpuCacheMode { return MTLCPUCacheModeDefaultCache; }
- (MTLHazardTrackingMode)hazardTrackingMode { return MTLHazardTrackingModeTracked; }
- (MTLResourceOptions)resourceOptions { return MTLResourceStorageModeShared; }
- (NSUInteger)allocatedSize { return _rowBytes * _height; }
- (NSUInteger)bufferBytesPerRow { return _rowBytes; }
- (id<MTLTexture>)parentTexture { return nil; }
- (id<MTLBuffer>)buffer { return nil; }
- (id<MTLResource>)rootResource { return nil; }
- (MTLTextureSwizzleChannels)swizzle { return MTLTextureSwizzleChannelsDefault; }
- (MTLPurgeableState)setPurgeableState:(MTLPurgeableState)state { (void)state; return MTLPurgeableStateNonVolatile; }
- (BOOL)isAliasable { return NO; }
- (void)makeAliasable { }
- (id<MTLHeap>)heap { return nil; }
- (NSUInteger)heapOffset { return 0; }

- (void)replaceRegion:(MTLRegion)region mipmapLevel:(NSUInteger)level slice:(NSUInteger)slice withBytes:(const void *)bytes
          bytesPerRow:(NSUInteger)bpr bytesPerImage:(NSUInteger)bpi
{
	(void)bpi;
	uint8_t *base = [self lv_base];
	NSUInteger bw, bh, bb;
	lv_block(_pixelFormat, &bw, &bh, &bb);
	if (level != 0 || base == NULL || bytes == NULL || slice >= _slices || region.origin.x >= _width) {
		return;
	}
	base += _rowBytes * _rows * slice;
	NSUInteger ox = region.origin.x / bw * bb, oy = region.origin.y / bh, rows = (region.size.height + bh - 1) / bh;
	NSUInteger w = MIN((region.size.width + bw - 1) / bw * bb, _rowBytes - ox);
	for (NSUInteger y = 0; y < rows && oy + y < _rows; y++) {
		memcpy(base + (oy + y) * _rowBytes + ox, (const uint8_t *)bytes + y * bpr, MIN(w, bpr ? bpr : w));
	}
}

- (void)replaceRegion:(MTLRegion)region mipmapLevel:(NSUInteger)level withBytes:(const void *)bytes bytesPerRow:(NSUInteger)bpr
{
	[self replaceRegion:region mipmapLevel:level slice:0 withBytes:bytes bytesPerRow:bpr bytesPerImage:0];
}

- (void)getBytes:(void *)out bytesPerRow:(NSUInteger)bpr bytesPerImage:(NSUInteger)bpi fromRegion:(MTLRegion)region
     mipmapLevel:(NSUInteger)level slice:(NSUInteger)slice
{
	(void)bpi;
	uint8_t *base = [self lv_base];
	NSUInteger bw, bh, bb;
	lv_block(_pixelFormat, &bw, &bh, &bb);
	if (level != 0 || base == NULL || out == NULL || slice >= _slices || region.origin.x >= _width) {
		return;
	}
	base += _rowBytes * _rows * slice;
	NSUInteger ox = region.origin.x / bw * bb, oy = region.origin.y / bh, rows = (region.size.height + bh - 1) / bh;
	NSUInteger w = MIN((region.size.width + bw - 1) / bw * bb, _rowBytes - ox);
	for (NSUInteger y = 0; y < rows && oy + y < _rows; y++) {
		memcpy((uint8_t *)out + y * bpr, base + (oy + y) * _rowBytes + ox, MIN(w, bpr ? bpr : w));
	}
}

- (void)getBytes:(void *)out bytesPerRow:(NSUInteger)bpr fromRegion:(MTLRegion)region mipmapLevel:(NSUInteger)level
{
	[self getBytes:out bytesPerRow:bpr bytesPerImage:0 fromRegion:region mipmapLevel:level slice:0];
}

- (id<MTLTexture>)newTextureViewWithPixelFormat:(MTLPixelFormat)pixelFormat
{
	(void)pixelFormat;
	return self;
}

/* clear to a colour (a render pass with loadAction Clear) */
- (void)lv_clear:(MTLClearColor)c
{
	uint8_t *base = [self lv_base];
	if (base == NULL) {
		return;
	}
	NSUInteger bpp = lv_bpp(_pixelFormat);
	uint8_t px[16] = { 0 };
	if (bpp == 4) {
		uint8_t r = (uint8_t)(c.red * 255.0 + 0.5), g = (uint8_t)(c.green * 255.0 + 0.5), b = (uint8_t)(c.blue * 255.0 + 0.5),
		    a = (uint8_t)(c.alpha * 255.0 + 0.5);
		BOOL bgr = _pixelFormat == MTLPixelFormatBGRA8Unorm || _pixelFormat == MTLPixelFormatBGRA8Unorm_sRGB;
		px[0] = bgr ? b : r;
		px[1] = g;
		px[2] = bgr ? r : b;
		px[3] = a;
	} else if (bpp == 8 && _pixelFormat == MTLPixelFormatRGBA16Float) {
		__fp16 h[4] = { (__fp16)c.red, (__fp16)c.green, (__fp16)c.blue, (__fp16)c.alpha };
		memcpy(px, h, 8);
	}
	if (lv_bpp(_pixelFormat) != 0 && _rows != _height) {
		return;                         /* (block-compressed: not a render target) */
	}
	for (NSUInteger y = 0; y < _height * (_iosurface != NULL ? 1 : _slices); y++) {
		uint8_t *row = base + y * _rowBytes;
		for (NSUInteger x = 0; x < _width; x++) {
			memcpy(row + x * bpp, px, bpp);
		}
	}
}
@end

/* ---- placeholder states ---- */
@implementation LVState
@end

/* ---- encoders: record nothing, the clears happen at commit ---- */
@implementation LVRenderEncoder
- (void)endEncoding
{
	self.ended = YES;
}
- (void)setRenderPipelineState:(id<MTLRenderPipelineState>)s { (void)s; }
- (void)setVertexBuffer:(id<MTLBuffer>)b offset:(NSUInteger)o atIndex:(NSUInteger)i { (void)b; (void)o; (void)i; }
- (void)setFragmentBuffer:(id<MTLBuffer>)b offset:(NSUInteger)o atIndex:(NSUInteger)i { (void)b; (void)o; (void)i; }
- (void)setVertexBytes:(const void *)p length:(NSUInteger)l atIndex:(NSUInteger)i { (void)p; (void)l; (void)i; }
- (void)setFragmentBytes:(const void *)p length:(NSUInteger)l atIndex:(NSUInteger)i { (void)p; (void)l; (void)i; }
- (void)setFragmentTexture:(id<MTLTexture>)t atIndex:(NSUInteger)i { (void)t; (void)i; }
- (void)setVertexTexture:(id<MTLTexture>)t atIndex:(NSUInteger)i { (void)t; (void)i; }
- (void)setFragmentSamplerState:(id<MTLSamplerState>)s atIndex:(NSUInteger)i { (void)s; (void)i; }
- (void)setVertexSamplerState:(id<MTLSamplerState>)s atIndex:(NSUInteger)i { (void)s; (void)i; }
- (void)setDepthStencilState:(id<MTLDepthStencilState>)s { (void)s; }
- (void)setCullMode:(MTLCullMode)m { (void)m; }
- (void)setFrontFacingWinding:(MTLWinding)w { (void)w; }
- (void)setViewport:(MTLViewport)v { (void)v; }
- (void)setScissorRect:(MTLScissorRect)r { (void)r; }
- (void)setTriangleFillMode:(MTLTriangleFillMode)m { (void)m; }
- (void)setBlendColorRed:(float)r green:(float)g blue:(float)b alpha:(float)a { (void)r; (void)g; (void)b; (void)a; }
- (void)setStencilReferenceValue:(uint32_t)v { (void)v; }
- (void)pushDebugGroup:(NSString *)s { (void)s; }
- (void)popDebugGroup { }
- (void)insertDebugSignpost:(NSString *)s { (void)s; }
- (void)drawPrimitives:(MTLPrimitiveType)t vertexStart:(NSUInteger)s vertexCount:(NSUInteger)c
{
	(void)t; (void)s; (void)c;
	self.draws++;
}
- (void)drawPrimitives:(MTLPrimitiveType)t vertexStart:(NSUInteger)s vertexCount:(NSUInteger)c instanceCount:(NSUInteger)n
{
	(void)t; (void)s; (void)c; (void)n;
	self.draws++;
}
- (void)drawIndexedPrimitives:(MTLPrimitiveType)t indexCount:(NSUInteger)c indexType:(MTLIndexType)it
                  indexBuffer:(id<MTLBuffer>)b indexBufferOffset:(NSUInteger)o
{
	(void)t; (void)c; (void)it; (void)b; (void)o;
	self.draws++;
}
- (void)drawIndexedPrimitives:(MTLPrimitiveType)t indexCount:(NSUInteger)c indexType:(MTLIndexType)it
                  indexBuffer:(id<MTLBuffer>)b indexBufferOffset:(NSUInteger)o instanceCount:(NSUInteger)n
{
	(void)t; (void)c; (void)it; (void)b; (void)o; (void)n;
	self.draws++;
}
@end

@implementation LVBlitEncoder
- (void)endEncoding { }
- (void)copyFromBuffer:(id<MTLBuffer>)src sourceOffset:(NSUInteger)so toBuffer:(id<MTLBuffer>)dst
     destinationOffset:(NSUInteger)d size:(NSUInteger)n
{
	memcpy((uint8_t *)dst.contents + d, (const uint8_t *)src.contents + so, n);
}
- (void)synchronizeResource:(id<MTLResource>)r { (void)r; }
- (void)generateMipmapsForTexture:(id<MTLTexture>)t { (void)t; }
- (void)fillBuffer:(id<MTLBuffer>)b range:(NSRange)r value:(uint8_t)v
{
	memset((uint8_t *)b.contents + r.location, v, r.length);
}
- (void)pushDebugGroup:(NSString *)s { (void)s; }
- (void)popDebugGroup { }
@end

@implementation LVComputeEncoder
- (void)endEncoding { }
- (void)setComputePipelineState:(id<MTLComputePipelineState>)s { (void)s; }
- (void)setBuffer:(id<MTLBuffer>)b offset:(NSUInteger)o atIndex:(NSUInteger)i { (void)b; (void)o; (void)i; }
- (void)setBytes:(const void *)p length:(NSUInteger)l atIndex:(NSUInteger)i { (void)p; (void)l; (void)i; }
- (void)setTexture:(id<MTLTexture>)t atIndex:(NSUInteger)i { (void)t; (void)i; }
- (void)setSamplerState:(id<MTLSamplerState>)s atIndex:(NSUInteger)i { (void)s; (void)i; }
- (void)dispatchThreadgroups:(MTLSize)g threadsPerThreadgroup:(MTLSize)t { (void)g; (void)t; }
- (void)dispatchThreads:(MTLSize)g threadsPerThreadgroup:(MTLSize)t { (void)g; (void)t; }
@end

/* ---- MTLCommandBuffer ---- */
@implementation LVCommandBuffer
- (instancetype)initWithQueue:(LVCommandQueue *)queue
{
	if ((self = [super initWithDevice:queue.device])) {
		_commandQueue = queue;
		_passes = [NSMutableArray array];
		_completed = [NSMutableArray array];
		_scheduled = [NSMutableArray array];
		_drawables = [NSMutableArray array];
		_status = MTLCommandBufferStatusNotEnqueued;
	}
	return self;
}

- (id<MTLRenderCommandEncoder>)renderCommandEncoderWithDescriptor:(MTLRenderPassDescriptor *)desc
{
	LVRenderEncoder *e = [[LVRenderEncoder alloc] initWithDevice:self.device];
	e.pass = [desc copy];
	[_passes addObject:e];
	return e;
}

- (id<MTLParallelRenderCommandEncoder>)parallelRenderCommandEncoderWithDescriptor:(MTLRenderPassDescriptor *)desc
{
	(void)desc;
	fprintf(stderr, "LVMetal: parallel render encoder asked (nil)\n");
	return nil;
}

- (id<MTLBlitCommandEncoder>)blitCommandEncoder
{
	return [[LVBlitEncoder alloc] initWithDevice:self.device];
}

- (id<MTLComputeCommandEncoder>)computeCommandEncoder
{
	return [[LVComputeEncoder alloc] initWithDevice:self.device];
}

- (id<MTLComputeCommandEncoder>)computeCommandEncoderWithDispatchType:(MTLDispatchType)t
{
	(void)t;
	return [self computeCommandEncoder];
}

- (void)addScheduledHandler:(MTLCommandBufferHandler)block { [_scheduled addObject:[block copy]]; }
- (void)addCompletedHandler:(MTLCommandBufferHandler)block { [_completed addObject:[block copy]]; }
- (void)presentDrawable:(id<MTLDrawable>)drawable { [_drawables addObject:drawable]; }
- (void)presentDrawable:(id<MTLDrawable>)drawable atTime:(CFTimeInterval)t { (void)t; [_drawables addObject:drawable]; }
- (void)enqueue { _status = MTLCommandBufferStatusEnqueued; }
- (void)waitUntilScheduled { }
- (void)waitUntilCompleted { }
- (NSError *)error { return nil; }
- (CFTimeInterval)kernelStartTime { return 0; }
- (CFTimeInterval)kernelEndTime { return 0; }
- (CFTimeInterval)GPUStartTime { return 0; }
- (CFTimeInterval)GPUEndTime { return 0; }
- (BOOL)retainedReferences { return YES; }
- (void)pushDebugGroup:(NSString *)s { (void)s; }
- (void)popDebugGroup { }

/* the work, on the CPU at once: clears; then the handlers and the drawables */
- (void)commit
{
	static unsigned told;
	NSUInteger draws = 0;
	for (LVRenderEncoder *e in _passes) {
		draws += e.draws;
		for (NSUInteger i = 0; i < 8; i++) {
			MTLRenderPassColorAttachmentDescriptor *a = e.pass.colorAttachments[i];
			if (a.texture != nil && a.loadAction == MTLLoadActionClear && [(id)a.texture isKindOfClass:[LVTexture class]]) {
				[(LVTexture *)a.texture lv_clear:a.clearColor];
			}
		}
	}
	if (told++ < 8) {
		fprintf(stderr, "LVMetal: commit: %lu passes, %lu draws (not drawn yet), %lu drawables\n", (unsigned long)_passes.count,
		    (unsigned long)draws, (unsigned long)_drawables.count);
	}
	_status = MTLCommandBufferStatusCompleted;
	for (MTLCommandBufferHandler h in _scheduled) {
		h(self);
	}
	for (id<MTLDrawable> d in _drawables) {
		[d present];
	}
	for (MTLCommandBufferHandler h in _completed) {
		h(self);
	}
}
@end

/* ---- MTLCommandQueue ---- */
@implementation LVCommandQueue
- (id<MTLCommandBuffer>)commandBuffer { return [[LVCommandBuffer alloc] initWithQueue:self]; }
- (id<MTLCommandBuffer>)commandBufferWithUnretainedReferences { return [self commandBuffer]; }
- (id<MTLCommandBuffer>)commandBufferWithDescriptor:(MTLCommandBufferDescriptor *)d { (void)d; return [self commandBuffer]; }
- (void)insertDebugCaptureBoundary { }
@end
