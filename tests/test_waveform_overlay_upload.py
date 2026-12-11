"""Execute authored overlay preparation/binding against copying fake Metal objects.

No device, GPU, audio or Cocoa window is created. Frozen pre-fix packet bytes
protect the existing geometry; real paused-request debt checks allocation failure.
"""
from pathlib import Path
import hashlib
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def authored_block(source, signature):
    start = source.index(signature)
    brace = source.index('{', start)
    depth, end = 1, brace + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


HEADERS = r'''#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <algorithm>
#include <array>
#include <cassert>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <memory>
#include <mutex>
#include <string>
#include <vector>
#include "PausedPresentation.h"
@interface CopyBuffer : NSObject
@property(nonatomic,strong) NSData *data;
@property(nonatomic,readonly) void *contents;
@property(nonatomic,readonly) NSUInteger length;
@end
@implementation CopyBuffer
- (void*)contents { return (void*)self.data.bytes; }
- (NSUInteger)length { return self.data.length; }
@end
@interface CopyDevice : NSObject
@property(nonatomic) BOOL failNext;
@property(nonatomic) NSUInteger allocations;
- (id<MTLBuffer>)newBufferWithBytes:(const void*)bytes length:(NSUInteger)length options:(MTLResourceOptions)options;
@end
@implementation CopyDevice
- (id<MTLBuffer>)newBufferWithBytes:(const void*)bytes length:(NSUInteger)length options:(MTLResourceOptions)options {
    assert(options == MTLResourceStorageModeShared);
    ++self.allocations;
    if (self.failNext) { self.failNext=NO; return nil; }
    CopyBuffer *buffer=[CopyBuffer new];
    buffer.data=[NSData dataWithBytes:bytes length:length];
    return (id<MTLBuffer>)buffer;
}
@end
@interface CopyEncoder : NSObject
@property(nonatomic,strong) id<MTLBuffer> bound;
@property(nonatomic) NSUInteger count, offset, index, draws;
- (void)setRenderPipelineState:(id)state;
- (void)setVertexBuffer:(id<MTLBuffer>)buffer offset:(NSUInteger)offset atIndex:(NSUInteger)index;
- (void)drawPrimitives:(MTLPrimitiveType)type vertexStart:(NSUInteger)start vertexCount:(NSUInteger)count;
@end
@implementation CopyEncoder
- (void)setRenderPipelineState:(id)state { assert(state); }
- (void)setVertexBuffer:(id<MTLBuffer>)buffer offset:(NSUInteger)offset atIndex:(NSUInteger)index {
    self.bound=buffer; self.offset=offset; self.index=index;
}
- (void)drawPrimitives:(MTLPrimitiveType)type vertexStart:(NSUInteger)start vertexCount:(NSUInteger)count {
    assert(type==MTLPrimitiveTypeTriangle && start==0);
    self.count=count; ++self.draws;
}
@end
@interface PausedLink : NSObject
@property(nonatomic) BOOL paused;
@end
@implementation PausedLink @end
constexpr unsigned kWaveMipLevels=32;
constexpr float kOverviewHeight=28, kRulerTop=31, kZoomTop=49;
'''

MAIN = r'''
};
static Uniforms scene(unsigned index,float zoom) {
    Uniforms u{}; u.pixelsPerSecond=zoom; u.widthPoints=1297;
    u.heightPoints=166; u.drawableScale=2; u.durationSeconds=178.6666667f;
    u.currentSeconds=12; u.currentMillis=12000;
    if(index==0) u.durationSeconds=0;
    if(index==2) { u.currentSeconds=12.125f;u.currentMillis=12125;u.currentMillisPhase=.375f; }
    if(index==5) { u.widthPoints=257.5f;u.heightPoints=130;u.currentSeconds=-1;u.currentMillis=0; }
    if(index==6) { u.widthPoints=4000;u.heightPoints=512;u.drawableScale=3;u.currentSeconds=190;u.currentMillis=190000; }
    if(index==7) { u.currentSeconds=3600.125f;u.currentMillis=3600125;u.currentMillisPhase=.875f;u.durationSeconds=7200; }
    return u;
}
static BeatPosition beat(unsigned index) {
    BeatPosition b{};b.bar=1;b.beat=1;
    if(index==3) {b.bar=128;b.beat=4;}
    if(index==4) {b.bar=UINT32_MAX;b.beat=255;}
    if(index==5) {b.bar=8;b.beat=8;}
    if(index==6) {b.bar=512;b.beat=16;}
    if(index==7) {b.bar=128;b.beat=2;}
    return b;
}
int main(int argc,const char **argv) { @autoreleasepool {
    assert(argc==2); OverlayHarness h;
    if(!strcmp(argv[1],"payload")) {
        const float zooms[]={24,32,48,64,92,128,184,256,384,576,864,1152,1500};
        for(uint32_t z=0;z<13;++z) for(uint32_t s=0;s<8;++s) {
            Uniforms u=scene(s,zooms[z]); BeatPosition b=beat(s); NSUInteger count=999;
            auto buffer=h.prepareOverlayBuffer(u,s<2?nullptr:&b,count);
            assert(buffer && count*52==buffer.length && buffer.length>4096);
            CopyEncoder *encoder=[CopyEncoder new];
            h.drawPlayhead((id<MTLRenderCommandEncoder>)encoder,buffer,count);
            assert(encoder.bound==buffer && encoder.offset==0 && encoder.index==0);
            assert(encoder.draws==1 && encoder.count==count);
            uint64_t n=count;
            fwrite(&z,4,1,stdout);fwrite(&s,4,1,stdout);fwrite(&n,8,1,stdout);
            fwrite(buffer.contents,1,buffer.length,stdout);
        }
        return 0;
    }
    auto u=scene(2,92);auto b=beat(2);NSUInteger count=777;
    auto first=h.prepareOverlayBuffer(u,&b,count);
    NSData *preserved=[NSData dataWithBytes:first.contents length:first.length];
    u.currentMillis=99000;u.widthPoints=800;
    auto second=h.prepareOverlayBuffer(u,&b,count);
    assert(second && second!=first);
    assert([preserved isEqualToData:((CopyBuffer*)first).data]);
    if(!strcmp(argv[1],"immutable")) return 0;
    assert(!strcmp(argv[1],"allocation-fail"));
    ((CopyDevice*)h.device_).failNext=YES;
    count=777;
    assert(!h.prepareOverlayBuffer(u,&b,count) && count==0);
    assert([preserved isEqualToData:((CopyBuffer*)first).data]);
    h.pausedPresentation_->beginGeneration(7);
    ((CopyDevice*)h.device_).failNext=YES;
    h.attempt(u);
    assert(h.error==-43 && h.sideEffects==0 && h.displayLink_.paused);
    assert(h.pausedPresentation_->beginDraw(false,10.05).action==SBPausedPresentation::Action::Pause);
    assert(h.pausedPresentation_->retryDue(10.101));
    assert(h.pausedPresentation_->beginDraw(false,10.101).action==SBPausedPresentation::Action::Draw);
    assert([preserved isEqualToData:((CopyBuffer*)first).data]);
}}
'''


def program(source):
    declarations = '\n'.join(authored_block(source, 'struct '+name+' {')+';'
                             for name in ('GridVertex','Uniforms','BeatPosition'))
    functions = '\n'.join(authored_block(source, signature) for signature in (
        '    static void addGridRect(', '    static void addGridText(',
        '    id<MTLBuffer> prepareOverlayBuffer(', '    void drawPlayhead(',
        '    void postponePausedDisplay('))
    branch = authored_block(source, '        if (!overlayBuffer)')
    harness = r'''
class OverlayHarness {
public:
    id<MTLDevice> device_=(id<MTLDevice>)[CopyDevice new];
    id<MTLRenderPipelineState> gridPipeline_=(id<MTLRenderPipelineState>)[NSObject new];
    PausedLink *displayLink_=[PausedLink new];
    std::shared_ptr<SBPausedPresentation> pausedPresentation_=std::make_shared<SBPausedPresentation>();
    std::vector<GridVertex> overlayScratch_;
    int error=0,sideEffects=0;
    void setError(int n,const char*) {error=n;}
    void attempt(const Uniforms &uniforms) {
        const double displayCallbackTime=10.0;
        const auto pausedDecision=pausedPresentation_->beginDraw(false,displayCallbackTime);
        assert(pausedDecision.action==SBPausedPresentation::Action::Draw);
        NSUInteger overlayVertexCount=0;
        id<MTLBuffer> overlayBuffer=prepareOverlayBuffer(uniforms,nullptr,overlayVertexCount);
BRANCH
        ++sideEffects;
    }
'''.replace('BRANCH',branch)
    return HEADERS+declarations+harness+functions+MAIN


class WaveformOverlayUpload(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.area=tempfile.TemporaryDirectory(prefix='soundbox-overlay-cpu-')
        cls.addClassCleanup(cls.area.cleanup)
        unit=Path(cls.area.name)/'overlay.mm';cls.binary=unit.with_suffix('')
        unit.write_text(program((ROOT/'native/SoundboxDeck.mm').read_text()))
        subprocess.run(['clang++','-std=c++20','-O2','-fobjc-arc','-framework','Foundation',
                        '-I',str(ROOT/'native'),str(unit),'-o',str(cls.binary)],
                       check=True,capture_output=True,text=True)

    def test_existing_overlay_geometry_bytes_and_draw_counts_remain_exact(self):
        payload=subprocess.check_output([str(self.binary),'payload'])
        offset=0;counts=[]
        while offset<len(payload):
            z,s,count=struct.unpack_from('<IIQ',payload,offset);offset+=16
            self.assertIn(z,range(13));self.assertIn(s,range(8))
            self.assertGreater(count*52,4096);counts.append((s,count))
            offset+=count*52
        self.assertEqual(offset,len(payload));self.assertEqual(len(counts),104)
        self.assertEqual({n for s,n in counts if s==0},{99})
        self.assertEqual({n for s,n in counts if s==1},{105})
        self.assertEqual({n for s,n in counts if s==2},{135})
        # Captured from the original authored pre-fix overlay construction,
        # before changing its binding. Includes large labels and both zoom ends.
        self.assertEqual(hashlib.sha256(payload).hexdigest(),'fd512525cc4109c77639c8835c7007f34a2b6f30af21808e45fea870203e75aa')

    def test_later_scratch_reuse_does_not_mutate_the_inflight_packet(self):
        subprocess.run([str(self.binary),'immutable'],check=True,capture_output=True)

    def test_allocation_failure_keeps_the_previous_packet_and_paused_repaint_debt(self):
        subprocess.run([str(self.binary),'allocation-fail'],check=True,capture_output=True)
