/* lavender: METAL-PLAN stage 1b - the objects LVMetalDevice hands out (LVMetalObjects.m) */
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <IOSurface/IOSurfaceRef.h>

NSUInteger lv_bpp(MTLPixelFormat f);

@interface LVObject : NSObject
@property (nonatomic, strong) id<MTLDevice> device;
@property (nonatomic, copy) NSString *label;
- (instancetype)initWithDevice:(id<MTLDevice>)device;
@end

@interface LVBuffer : LVObject <MTLBuffer> {
@public
	void *_mem;
	BOOL _freeWhenDone;
}
@property (nonatomic, readonly) NSUInteger length;
@property (nonatomic, readonly) MTLResourceOptions resourceOptions;
- (instancetype)initWithDevice:(id<MTLDevice>)device length:(NSUInteger)length options:(MTLResourceOptions)options
                         bytes:(const void *)bytes;
@end

@interface LVTexture : LVObject <MTLTexture> {
@public
	uint8_t *_mem;
	IOSurfaceRef _iosurface;
	NSUInteger _iosurfacePlane, _rowBytes, _slices, _rows;
}
@property (nonatomic, readonly) MTLTextureType textureType;
@property (nonatomic, readonly) MTLPixelFormat pixelFormat;
@property (nonatomic, readonly) NSUInteger width, height, depth, mipmapLevelCount, arrayLength, sampleCount;
@property (nonatomic, readonly) MTLTextureUsage usage;
@property (nonatomic, readonly) MTLStorageMode storageMode;
- (instancetype)initWithDevice:(id<MTLDevice>)device descriptor:(MTLTextureDescriptor *)d iosurface:(IOSurfaceRef)surface
                         plane:(NSUInteger)plane;
- (void)lv_clear:(MTLClearColor)c;
@end

@interface LVState : LVObject <MTLRenderPipelineState, MTLComputePipelineState, MTLSamplerState, MTLDepthStencilState>
@end

@interface LVRenderEncoder : LVObject <MTLRenderCommandEncoder>
@property (nonatomic, strong) MTLRenderPassDescriptor *pass;
@property (nonatomic) NSUInteger draws;
@property (nonatomic) BOOL ended;
@end

@interface LVBlitEncoder : LVObject <MTLBlitCommandEncoder>
@end

@interface LVComputeEncoder : LVObject <MTLComputeCommandEncoder>
@end

@interface LVCommandQueue : LVObject <MTLCommandQueue>
@end

@interface LVCommandBuffer : LVObject <MTLCommandBuffer> {
	NSMutableArray *_passes, *_completed, *_scheduled, *_drawables;
}
@property (nonatomic, readonly, strong) id<MTLCommandQueue> commandQueue;
@property (nonatomic, readonly) MTLCommandBufferStatus status;
- (instancetype)initWithQueue:(LVCommandQueue *)queue;
@end
