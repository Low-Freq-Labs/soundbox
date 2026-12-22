// Headless production-kernel/fragment frames. No AppKit, audio or user state.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <string>
#include <vector>
#include "waveform_test_uniforms.h"

struct WaveSample { float height, r, g, b; };
struct Envelope { uint16_t upper, lower; int16_t minimum, maximum; };
struct Clock { uint32_t waveIndex; float wavePhase; uint32_t detailIndex; float detailPhase; };

template<class T> static id<MTLBuffer> buffer(id<MTLDevice> device, const std::vector<T>& values) {
    return [device newBufferWithBytes:values.data() length:values.size()*sizeof(T)
        options:MTLResourceStorageModeShared];
}

static double linear(double value) {
    return value <= .04045 ? value / 12.92 : std::pow((value + .055) / 1.055, 2.4);
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc != 4) return 2;
        NSError *error = nil;
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        NSString *source = [NSString stringWithContentsOfFile:@(argv[1])
            encoding:NSUTF8StringEncoding error:&error];
        if (!device || !source) return 3;
        id<MTLLibrary> library = [device newLibraryWithSource:source
            options:[MTLCompileOptions new] error:&error];
        if (!library) { fprintf(stderr, "%s\n", error.description.UTF8String); return 4; }
        id<MTLComputePipelineState> compute = [device newComputePipelineStateWithFunction:
            [library newFunctionWithName:@"wave_attribute_kernel"] error:&error];
        id<MTLComputePipelineState> redOverviewCompute = [device newComputePipelineStateWithFunction:
            [library newFunctionWithName:@"rgb_red_overview_gain_kernel"] error:&error];
        MTLRenderPipelineDescriptor *description = [MTLRenderPipelineDescriptor new];
        description.vertexFunction = [library newFunctionWithName:@"wave_surface_vertex"];
        description.fragmentFunction = [library newFunctionWithName:@"wave_surface_fragment"
            constantValues:[MTLFunctionConstantValues new] error:&error];
        description.colorAttachments[0].pixelFormat = MTLPixelFormatBGRA8Unorm_sRGB;
        id<MTLRenderPipelineState> render = [device newRenderPipelineStateWithDescriptor:description error:&error];
        if (!compute || !redOverviewCompute || !render) { fprintf(stderr, "%s\n", error.description.UTF8String); return 5; }
        NSString *directory = @(argv[2]);
        if (![[NSFileManager defaultManager] createDirectoryAtPath:directory
                withIntermediateDirectories:YES attributes:nil error:&error]) return 6;
        const bool rgbOnly = std::string(argv[3]) == "rgb";
        const bool redStripes = std::string(argv[3]) == "red-stripes";
        const bool verifySpecialization = std::string(argv[3]) == "specialized";
        const bool variedBands = verifySpecialization || std::string(argv[3]) == "all-variable-bands";
        id<MTLRenderPipelineState> resolve = nil;
        if (!rgbOnly && !variedBands) {
            description.fragmentFunction = [library newFunctionWithName:@"rgb_resolve_fragment"];
            if (!description.fragmentFunction) return 11;
            resolve = [device newRenderPipelineStateWithDescriptor:description error:&error];
            if (!resolve) return 5;
        }
        id<MTLRenderPipelineState> specialized[4] = {nil,nil,nil,nil};
        if (verifySpecialization) {
            const uint32_t modes[] = {0u,0u,3u,2u}, bands[] = {0u,1u,1u,0u};
            for (size_t index=0;index<4;++index) {
                MTLFunctionConstantValues *values = [MTLFunctionConstantValues new];
                if (index != 3) [values setConstantValue:&modes[index] type:MTLDataTypeUInt atIndex:0];
                [values setConstantValue:&bands[index] type:MTLDataTypeUInt atIndex:1];
                description.fragmentFunction = [library newFunctionWithName:@"wave_surface_fragment"
                    constantValues:values error:&error];
                if (!description.fragmentFunction) return 11;
                specialized[index] = [device newRenderPipelineStateWithDescriptor:description error:&error];
                if (!specialized[index]) return 11;
            }
        }
        id<MTLCommandQueue> queue = [device newCommandQueue];
        constexpr uint32_t waveCount = 14400, detailCount = 96000;
        Uniforms shape{};
        shape.samplesPerSecond = 150; shape.sampleCount = waveCount;
        shape.audioDetailSamplesPerSecond = 1000; shape.audioDetailSampleCount = detailCount;
        std::vector<WaveSample> waves[3];
        for (uint32_t i = 0; i < waveCount; ++i) {
            const float height = .42f + .15f * std::sin(i*.071f);
            // Distinct palettes/heights catch accidental use of selected-mode
            // data as the common RGB geometry source.
            waves[0].push_back({height*.75f, .08f, .80f, .86f});
            if (redStripes && (i/12)%2) {
                waves[1].push_back({height, .95f, .05f, .1f});
            } else {
                waves[1].push_back({height, .35f+.2f*std::sin(i*.09f), .35f, .7f});
            }
            if (variedBands) {
                const float low=.28f+.23f*std::sin(i*.037f);
                const float mid=.24f+.21f*std::cos(i*.091f);
                const float high=.20f+.18f*std::sin(i*.153f+.7f);
                const float peak=std::max({low,mid,high});
                waves[2].push_back({peak,low/peak,mid/peak,high/peak});
            } else waves[2].push_back({height*.55f, 1.f, .58f, .21f});
        }
        uint32_t offset = 0, count = waveCount;
        while (count) {
            uint32_t level = shape.waveMipCount++;
            shape.waveMipOffsets[level] = offset; shape.waveMipCounts[level] = count;
            if (count == 1) break;
            for (uint32_t modeIndex=0;modeIndex<3;++modeIndex) {
                auto &stream=waves[modeIndex];
                for (uint32_t i = 0; i < count; i += 2) {
                    const WaveSample a = stream[offset+i];
                    const WaveSample b = stream[offset+std::min(i+1,count-1)];
                    if (variedBands && modeIndex==2) {
                        const float low=std::max(a.r*a.height,b.r*b.height);
                        const float mid=std::max(a.g*a.height,b.g*b.height);
                        const float high=std::max(a.b*a.height,b.b*b.height);
                        const float peak=std::max({low,mid,high});
                        stream.push_back({peak,low/peak,mid/peak,high/peak});
                    } else {
                        const float weight = a.height+b.height;
                        stream.push_back({std::max(a.height,b.height),
                            (a.r*a.height+b.r*b.height)/weight,
                            (a.g*a.height+b.g*b.height)/weight,
                            (a.b*a.height+b.b*b.height)/weight});
                    }
                }
            }
            offset += count; count = (count+1)/2;
        }
        std::vector<Envelope> base;
        for (uint32_t i = 0; i < detailCount; ++i) {
            const float center = .31f*std::sin(i*.019f)+.08f*std::sin(i*.043f);
            const float radius = .015f+.17f*(.5f+.5f*std::sin(i*.013f));
            const int16_t lo = int16_t(std::lround((center-radius)*32767));
            const int16_t hi = int16_t(std::lround((center+radius)*32767));
            base.push_back({uint16_t(std::max(0,int(hi))*2),
                uint16_t(std::max(0,-int(lo))*2),lo,hi});
        }
        std::vector<Envelope> details;
        for (uint32_t divisor : {1u,2u,3u,4u,6u,8u,12u,16u,24u,32u,48u,64u}) {
            const uint32_t level = shape.audioDetailMipCount++;
            shape.audioDetailMipOffsets[level] = uint32_t(details.size());
            shape.audioDetailMipDivisors[level] = divisor;
            for (uint32_t i = 0; i < detailCount; i += divisor) {
                Envelope peak = base[i];
                for (uint32_t j = i+1; j < std::min(i+divisor,detailCount); ++j) {
                    peak.upper = std::max(peak.upper,base[j].upper);
                    peak.lower = std::max(peak.lower,base[j].lower);
                    peak.minimum = std::min(peak.minimum,base[j].minimum);
                    peak.maximum = std::max(peak.maximum,base[j].maximum);
                }
                details.push_back(peak);
            }
            shape.audioDetailMipCounts[level] = (detailCount+divisor-1)/divisor;
        }
        // Exercise the runtime's indexed finest-curve path in every real
        // frame, while retaining all existing source packets and mip data.
        const auto merge = [](Envelope a, Envelope b) {
            return Envelope{std::max(a.upper,b.upper),std::max(a.lower,b.lower),
                std::min(a.minimum,b.minimum),std::max(a.maximum,b.maximum)};
        };
        shape.audioDetailRangeOffset = uint32_t(details.size());
        shape.audioDetailRangeLeafCount = 1;
        const uint32_t blocks = (detailCount+31)/32;
        while (shape.audioDetailRangeLeafCount < blocks) {
            shape.audioDetailRangeLeafCount *= 2;
        }
        const uint32_t leaves = shape.audioDetailRangeLeafCount;
        const uint32_t tree = shape.audioDetailRangeOffset;
        details.resize(details.size()+2*leaves,
            Envelope{0,0,std::numeric_limits<int16_t>::max(),
                std::numeric_limits<int16_t>::min()});
        for (uint32_t i=0;i<detailCount;++i) {
            Envelope &leaf = details[tree+leaves+i/32];
            leaf = merge(leaf,base[i]);
        }
        for (uint32_t node=leaves-1;node>0;--node) {
            details[tree+node] = merge(details[tree+node*2],details[tree+node*2+1]);
        }
        id<MTLBuffer> waveBuffers[3] = {buffer(device,waves[0]),buffer(device,waves[1]),buffer(device,waves[2])};
        id<MTLBuffer> detailBuffer = buffer(device,details);
        NSMutableArray *cases = [NSMutableArray new];
        for (bool audioDetail : {false,true}) for (uint32_t scale : {1u,2u}) for (float zoom : {24.f,32.f,48.f,64.f,92.f,128.f,184.f,256.f,384.f,576.f,864.f,1152.f,1500.f})
        for (float phase : {0.f,.375f,.875f}) for (uint32_t mode : {0u,1u,2u,3u,4u}) {
            if (verifySpecialization) {
                if (mode == 1) continue;
            } else if (mode == 0 || mode == 4) continue;
            if (rgbOnly && mode != 2) continue;
            if (redStripes && mode != 2) continue;
            // Test kind 4 exercises legacy transport with active band data.
            const uint32_t stream = mode == 0 ? 1 : mode == 4 ? 2 : mode-1;
            Uniforms u = shape;
            u.widthPoints = 96; u.heightPoints = 166; u.durationSeconds = 96;
            u.drawableScale = scale; u.drawableWidthPixels = 96*scale;
            u.pixelsPerSecond = zoom; u.waveformMode = mode == 4 ? 0 : mode; u.threeBandActive = mode == 3 || mode == 4;
            if (!audioDetail) { u.audioDetailSampleCount = 0; u.audioDetailMipCount = 0; }
            u.waveAttributeCount = u.drawableWidthPixels*4+512;
            u.waveAttributeSamplesPerPixel = 4; u.waveAttributeCurrentOffset = phase; u.waveAttributeValid = 1;
            const double second = 50.123;
            u.waveCurrentIndex = uint32_t(second*150); u.waveCurrentPhase = float(second*150-u.waveCurrentIndex);
            u.audioDetailCurrentIndex = uint32_t(second*1000); u.audioDetailCurrentPhase = float(second*1000-u.audioDetailCurrentIndex);
            std::vector<Clock> clocks;
            const double start = second-double(u.waveAttributeCount/2)/(zoom*scale*4);
            for (uint32_t at = 0; at < u.waveAttributeCount; at += 128) {
                const double t = start+double(at)/(zoom*scale*4);
                const uint32_t wave = uint32_t(t*150), detail = uint32_t(t*1000);
                clocks.push_back({wave,float(t*150-wave),detail,float(t*1000-detail)});
            }
            Uniforms geometry = u; geometry.waveformMode = 2; geometry.threeBandActive = 0;
            id<MTLBuffer> attributes = [device newBufferWithLength:u.waveAttributeCount*32 options:MTLResourceStorageModeShared];
            id<MTLBuffer> blueInner = [device newBufferWithLength:u.waveAttributeCount*16 options:MTLResourceStorageModeShared];
            std::vector<float> emptyPreview(8,0.f);
            id<MTLBuffer> blueOverview = buffer(device,emptyPreview);
            id<MTLBuffer> clockBuffer = buffer(device,clocks);
            MTLTextureDescriptor *textureInfo = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:
                MTLPixelFormatBGRA8Unorm_sRGB width:96*scale height:166*scale mipmapped:NO];
            textureInfo.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
            textureInfo.storageMode = MTLStorageModeShared;
            id<MTLTexture> texture = [device newTextureWithDescriptor:textureInfo];
            id<MTLBuffer> redOverviewGains = [device newBufferWithLength:u.drawableWidthPixels*sizeof(float)
                options:MTLResourceStorageModePrivate];
            if (!attributes || !blueInner || !blueOverview || !clockBuffer || !texture || !redOverviewGains) return 7;
            id<MTLCommandBuffer> commands = [queue commandBuffer];
            if (mode == 2) {
                // The miniature uses its own whole-track footprint and 128-point
                // reference, independently of the main zoom or attribute pass.
                Uniforms miniature = u;
                miniature.pixelsPerSecond = 128;
                miniature.heightPoints = 28;
                id<MTLComputeCommandEncoder> mini = [commands computeCommandEncoder];
                [mini setComputePipelineState:redOverviewCompute];
                [mini setBuffer:waveBuffers[1] offset:0 atIndex:0];
                [mini setBytes:&miniature length:sizeof(miniature) atIndex:1];
                [mini setBuffer:redOverviewGains offset:0 atIndex:9];
                [mini dispatchThreads:MTLSizeMake(u.drawableWidthPixels,1,1)
                    threadsPerThreadgroup:MTLSizeMake(std::min<NSUInteger>(u.drawableWidthPixels,
                        redOverviewCompute.maxTotalThreadsPerThreadgroup),1,1)];
                [mini endEncoding];
            }
            id<MTLComputeCommandEncoder> encoder = [commands computeCommandEncoder];
            [encoder setComputePipelineState:compute];
            [encoder setBuffer:waveBuffers[stream] offset:0 atIndex:0];
            [encoder setBytes:&u length:sizeof(u) atIndex:1];
            [encoder setBuffer:detailBuffer offset:0 atIndex:4];
            [encoder setBuffer:attributes offset:0 atIndex:5];
            [encoder setBuffer:clockBuffer offset:0 atIndex:6];
            [encoder setBuffer:waveBuffers[1] offset:0 atIndex:7];
            [encoder setBytes:&geometry length:sizeof(geometry) atIndex:8];
            [encoder setBuffer:blueInner offset:0 atIndex:9];
            [encoder dispatchThreads:MTLSizeMake(u.waveAttributeCount,1,1)
                threadsPerThreadgroup:MTLSizeMake(std::min<NSUInteger>(u.waveAttributeCount,compute.maxTotalThreadsPerThreadgroup),1,1)];
            [encoder endEncoding];
            if (verifySpecialization) {
                [commands commit]; [commands waitUntilCompleted];
                if (commands.status != MTLCommandBufferStatusCompleted) return 8;
            }
            NSData *genericPixels = nil;
            for (int variant=0;variant<(verifySpecialization ? 2 : 1);++variant) {
                if (verifySpecialization) commands = [queue commandBuffer];
                MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
                pass.colorAttachments[0].texture = texture;
                pass.colorAttachments[0].loadAction = MTLLoadActionClear;
                pass.colorAttachments[0].storeAction = MTLStoreActionStore;
                pass.colorAttachments[0].clearColor = MTLClearColorMake(linear(13./255),linear(14./255),linear(18./255),mode == 2 ? 0 : 1);
                id<MTLRenderCommandEncoder> painter = [commands renderCommandEncoderWithDescriptor:pass];
                const size_t specializedIndex = mode == 0 ? 0 : mode == 4 ? 1 : mode == 2 ? 3 : 2;
                [painter setRenderPipelineState:variant ? specialized[specializedIndex] : render];
                [painter setFragmentBuffer:waveBuffers[stream] offset:0 atIndex:0];
                [painter setFragmentBytes:&u length:sizeof(u) atIndex:1];
                [painter setFragmentBuffer:detailBuffer offset:0 atIndex:4];
                [painter setFragmentBuffer:attributes offset:0 atIndex:5];
                [painter setFragmentBuffer:blueOverview offset:0 atIndex:6];
                [painter setFragmentBuffer:blueInner offset:0 atIndex:7];
                [painter setFragmentBuffer:blueOverview offset:0 atIndex:8];
                [painter setFragmentBuffer:redOverviewGains offset:0 atIndex:9];
                [painter drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
                [painter endEncoding];
                if (redStripes) {
                    // A solid row with narrow colour stripes distinguishes filter
                    // widths even when the source spans many pixels per sample.
                    std::vector<uint32_t> stripe(u.drawableWidthPixels);
                    for (size_t x = 0; x < stripe.size(); ++x) {
                        stripe[x] = (x / 3) % 2 ? 0xfffa1020 : 0xff1050f0;
                    }
                    id<MTLBuffer> row = buffer(device, stripe);
                    id<MTLBlitCommandEncoder> blit = [commands blitCommandEncoder];
                    [blit copyFromBuffer:row sourceOffset:0 sourceBytesPerRow:stripe.size()*4
                        sourceBytesPerImage:stripe.size()*4 sourceSize:MTLSizeMake(stripe.size(),1,1)
                        toTexture:texture destinationSlice:0 destinationLevel:0
                        destinationOrigin:MTLOriginMake(0,100*scale,0)];
                    [blit endEncoding];
                }
                id<MTLTexture> resolved = nil;
                if (mode == 2 && resolve) {
                    resolved = [device newTextureWithDescriptor:textureInfo];
                    if (!resolved) return 7;
                    pass.colorAttachments[0].texture = resolved;
                    pass.colorAttachments[0].loadAction = MTLLoadActionDontCare;
                    painter = [commands renderCommandEncoderWithDescriptor:pass];
                    [painter setRenderPipelineState:resolve];
                    [painter setFragmentTexture:texture atIndex:0];
                    [painter setFragmentBytes:&u length:sizeof(u) atIndex:1];
                    [painter drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
                    [painter endEncoding];
                }
                [commands commit]; [commands waitUntilCompleted];
                if (commands.status != MTLCommandBufferStatusCompleted) {
                    fprintf(stderr,"%s\n",commands.error.description.UTF8String);return 8;
                }
                NSString *name = [NSString stringWithFormat:@"%u-%.0f-%u-%.3f-%u",scale,zoom,mode,phase,audioDetail];
                NSMutableData *pixels = [NSMutableData dataWithLength:96*scale*166*scale*4];
                [texture getBytes:pixels.mutableBytes bytesPerRow:96*scale*4
                    fromRegion:MTLRegionMake2D(0,0,96*scale,166*scale) mipmapLevel:0];
                if (verifySpecialization && variant == 0) {
                    genericPixels = [pixels copy];
                    continue;
                }
                NSData *values = [NSData dataWithBytes:attributes.contents length:attributes.length];
                NSString *pixelName = [name stringByAppendingString:@".bgra"];
                NSString *attributeName = [name stringByAppendingString:@".attributes"];
                if (![pixels writeToFile:[directory stringByAppendingPathComponent:pixelName] atomically:YES]
                        || ![values writeToFile:[directory stringByAppendingPathComponent:attributeName] atomically:YES]) return 9;
                if (resolved) {
                    [resolved getBytes:pixels.mutableBytes bytesPerRow:96*scale*4
                        fromRegion:MTLRegionMake2D(0,0,96*scale,166*scale) mipmapLevel:0];
                    NSString *outputName = [name stringByAppendingString:@".resolved.bgra"];
                    if (![pixels writeToFile:[directory stringByAppendingPathComponent:outputName] atomically:YES]) return 9;
                }
                NSString *genericName = [name stringByAppendingString:@".generic.bgra"];
                if (verifySpecialization && ![genericPixels writeToFile:
                        [directory stringByAppendingPathComponent:genericName] atomically:YES]) return 9;
                [cases addObject:@{@"mode":@(mode),@"scale":@(scale),@"zoom":@(zoom),@"phase":@(phase),
                    @"detail":@(audioDetail),
                    @"range_offset":@(u.audioDetailRangeOffset),
                    @"range_leaf_count":@(u.audioDetailRangeLeafCount),
                    @"width":@(96*scale),@"height":@(166*scale),@"attributes":@(u.waveAttributeCount),
                    @"pixels":pixelName,@"values":attributeName,@"generic_pixels":genericName}];
            }
        }
        NSData *manifest = [NSJSONSerialization dataWithJSONObject:cases options:NSJSONWritingPrettyPrinted error:&error];
        return [manifest writeToFile:[directory stringByAppendingPathComponent:@"cases.json"] atomically:YES] ? 0 : 10;
    }
}
