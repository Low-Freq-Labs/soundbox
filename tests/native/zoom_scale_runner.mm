// Headless production zoom queries. No AppKit, audio, source files or AppData.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <cstdint>
#include <cstdio>
#include <cstring>

int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc != 4) return 2;
        NSError *error = nil;
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        NSString *source = [NSString stringWithContentsOfFile:@(argv[1])
            encoding:NSUTF8StringEncoding error:&error];
        NSData *input = [NSData dataWithContentsOfFile:@(argv[2])];
        if (!device || !source || input.length < 8) return 3;
        uint32_t header[2];
        std::memcpy(header, input.bytes, sizeof(header));
        const NSUInteger queryBytes = NSUInteger(header[0])*32;
        const NSUInteger sampleBytes = NSUInteger(header[1])*8;
        if (!header[0] || !header[1] || input.length != 8+queryBytes+sampleBytes) return 4;
        id<MTLLibrary> library = [device newLibraryWithSource:source
            options:[MTLCompileOptions new] error:&error];
        if (!library) { fprintf(stderr, "%s\n", error.description.UTF8String); return 5; }
        id<MTLComputePipelineState> pipeline = [device newComputePipelineStateWithFunction:
            [library newFunctionWithName:@"audit_math"] error:&error];
        if (!pipeline) { fprintf(stderr, "%s\n", error.description.UTF8String); return 6; }
        const auto *bytes = static_cast<const uint8_t *>(input.bytes);
        id<MTLBuffer> queries = [device newBufferWithBytes:bytes+8 length:queryBytes
            options:MTLResourceStorageModeShared];
        id<MTLBuffer> samples = [device newBufferWithBytes:bytes+8+queryBytes length:sampleBytes
            options:MTLResourceStorageModeShared];
        id<MTLBuffer> output = [device newBufferWithLength:NSUInteger(header[0])*16*sizeof(float)
            options:MTLResourceStorageModeShared];
        if (!queries || !samples || !output) return 7;
        id<MTLCommandQueue> queue = [device newCommandQueue];
        id<MTLCommandBuffer> commands = [queue commandBuffer];
        id<MTLComputeCommandEncoder> encoder = [commands computeCommandEncoder];
        [encoder setComputePipelineState:pipeline];
        [encoder setBuffer:queries offset:0 atIndex:0];
        [encoder setBuffer:samples offset:0 atIndex:1];
        [encoder setBuffer:output offset:0 atIndex:2];
        [encoder dispatchThreads:MTLSizeMake(header[0], 1, 1)
            threadsPerThreadgroup:MTLSizeMake(MIN(header[0], pipeline.maxTotalThreadsPerThreadgroup), 1, 1)];
        [encoder endEncoding];
        [commands commit];
        [commands waitUntilCompleted];
        if (commands.status != MTLCommandBufferStatusCompleted) {
            fprintf(stderr, "%s\n", commands.error.description.UTF8String); return 8;
        }
        NSData *result = [NSData dataWithBytes:output.contents length:output.length];
        return [result writeToFile:@(argv[3]) options:NSDataWritingAtomic error:&error] ? 0 : 9;
    }
}
