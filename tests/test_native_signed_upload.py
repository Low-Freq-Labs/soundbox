"""Exact signed waveform payload and transactional native-upload failure paths.

The actual authored method runs against fake shared Metal buffers. No Cocoa,
GPU context, audio source, native diagnostic ABI or duplicated transfer math.
"""
from pathlib import Path
import hashlib
import subprocess
import tempfile
import unittest

from tests.support.native_source import native_deck_source, native_deck_method

HEADERS = r"""#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <mutex>
#include <vector>
// Exact method output uses a bounded fake shared buffer, not a GPU/context.
@interface TestSharedBuffer : NSObject {
    NSMutableData *storage_;
}
@property(nonatomic, readonly) void *contents;
@property(nonatomic, readonly) NSUInteger length;
- (instancetype)initWithLength:(NSUInteger)length;
@end
@implementation TestSharedBuffer
- (instancetype)initWithLength:(NSUInteger)length {
    if ((self = [super init])) storage_ = [NSMutableData dataWithLength:length];
    return self;
}
- (void *)contents { return storage_.mutableBytes; }
- (NSUInteger)length { return storage_.length; }
@end
@interface TestSharedDevice : NSObject
- (id<MTLBuffer>)newBufferWithLength:(NSUInteger)length options:(MTLResourceOptions)options;
- (id<MTLBuffer>)newBufferWithBytes:(const void *)bytes length:(NSUInteger)length options:(MTLResourceOptions)options;
@end
@implementation TestSharedDevice
- (id<MTLBuffer>)newBufferWithLength:(NSUInteger)length options:(MTLResourceOptions)options {
    (void)options;
    return (id<MTLBuffer>)[[TestSharedBuffer alloc] initWithLength:length];
}
- (id<MTLBuffer>)newBufferWithBytes:(const void *)bytes length:(NSUInteger)length options:(MTLResourceOptions)options {
    id<MTLBuffer> buffer = [self newBufferWithLength:length options:options];
    std::memcpy(buffer.contents,bytes,length);
    return buffer;
}
@end
constexpr size_t kWaveMipLevels = 32;
"""

WRAPPER = r"""
// Test-only generation observes actual production load boundaries, permitting
// deterministic supersession without depending on thread scheduling.
struct ObservedGeneration {
    uint64_t value = 7;
    size_t loads = 0;
    size_t supersedeAt = 0;
    uint64_t load(std::memory_order) {
        ++loads;
        if (supersedeAt && loads >= supersedeAt) value = 8;
        return value;
    }
};
class UploadHarness {
public:
    id<MTLDevice> device_ = (id<MTLDevice>)[TestSharedDevice new];
    id<MTLBuffer> audioDetailBuffer_ = nil;
    ObservedGeneration renderGeneration_;
    std::mutex renderMutex_;
    std::atomic<uint64_t> waveformRevision_{1};
    NSUInteger audioDetailSampleCount_ = 0;
    NSUInteger audioDetailMipCount_ = 0;
    float audioDetailSamplesPerSecond_ = 0;
    uint32_t audioDetailRangeOffset_ = 0;
    uint32_t audioDetailRangeLeafCount_ = 0;
    std::array<uint32_t, kWaveMipLevels> audioDetailMipOffsets_{};
    std::array<uint32_t, kWaveMipLevels> audioDetailMipCounts_{};
    std::array<uint32_t, kWaveMipLevels> audioDetailMipDivisors_{};
    int error = 0;
    void setError(int number, const char *) { error = number; }
"""

MAIN = r"""
};
int main(int argc, const char **argv) { @autoreleasepool {
    if (argc != 2) return 2;
    UploadHarness deck;
    if (!deck.device_) return 3;
    std::vector<int16_t> minimum, maximum;
    constexpr uint32_t base = 65536;
    const uint32_t divisors[] = {1,2,3};
    const uint32_t counts[] = {base, base/2, (base+2)/3};
    // Exhaustive all signed values, then mixed endpoint combinations across
    // mip boundaries, including zero, unipolar, extrema and asymmetric rows.
    for (uint32_t i = 0; i < base; ++i) {
        const auto value = static_cast<int16_t>(i);
        minimum.push_back(value); maximum.push_back(value);
    }
    uint32_t random = 0x85bc9341;
    for (size_t i = base; i < base+counts[1]+counts[2]; ++i) {
        random = random*1664525u+1013904223u;
        const auto a = static_cast<int16_t>(random >> 16);
        random = random*1664525u+1013904223u;
        const auto b = static_cast<int16_t>(random >> 16);
        minimum.push_back(std::min(a,b)); maximum.push_back(std::max(a,b));
    }
    const bool bytes = std::strcmp(argv[1],"bytes") == 0;
    const bool fail = std::strcmp(argv[1],"allocation-fail") == 0;
    const bool staleStart = std::strcmp(argv[1],"stale-start") == 0;
    const bool staleMiddle = std::strcmp(argv[1],"stale-middle") == 0;
    const bool staleTree = std::strcmp(argv[1],"stale-tree") == 0;
    const bool staleFinal = std::strcmp(argv[1],"stale-final") == 0;
    const bool badRange = std::strcmp(argv[1],"bad-range") == 0;
    const bool badRate = std::strcmp(argv[1],"bad-rate") == 0;
    const bool badLayout = std::strcmp(argv[1],"bad-layout") == 0;
    const bool badMips = std::strcmp(argv[1],"bad-mips") == 0;
    if (!(bytes||fail||staleStart||staleMiddle||staleTree||staleFinal||badRange||badMips||badRate||badLayout)) return 4;
    // Install a sentinel first. Failed candidates must not replace existing
    // bytes, shape, mip descriptors or revision under any failure path.
    const int16_t low = -100, high = 200;
    const uint32_t one = 1;
    if (!deck.setAudioDetailRangeMips16(&low,&high,&one,&one,1,1,150,7)) return 5;
    id<MTLBuffer> previous = deck.audioDetailBuffer_;
    const auto revision = deck.waveformRevision_.load();
    const auto previousOffsets = deck.audioDetailMipOffsets_;
    const auto previousCounts = deck.audioDetailMipCounts_;
    const auto previousDivisors = deck.audioDetailMipDivisors_;
    const auto previousRangeOffset = deck.audioDetailRangeOffset_;
    const auto previousRangeLeafCount = deck.audioDetailRangeLeafCount_;
    std::vector<uint8_t> previousBytes(previous.length);
    std::memcpy(previousBytes.data(),previous.contents,previousBytes.size());
    deck.renderGeneration_.loads = 0;
    if (fail) deck.device_ = nil;
    if (staleStart) deck.renderGeneration_.supersedeAt = 1;
    if (staleMiddle) deck.renderGeneration_.supersedeAt = 4;
    if (staleTree) deck.renderGeneration_.supersedeAt = 1 + (minimum.size()+4095)/4096 + 3;
    // Determine final load count from a complete production-method invocation;
    // then supersede at that exact last load in an independently initialized deck.
    if (staleFinal) {
        UploadHarness complete;
        if (!complete.setAudioDetailRangeMips16(minimum.data(),maximum.data(),counts,divisors,3,base,1000,7)) return 6;
        deck.renderGeneration_.supersedeAt = complete.renderGeneration_.loads;
    }
    if (badRange) { minimum[50000] = 200; maximum[50000] = -100; }
    uint32_t candidateCounts[] = {counts[0],counts[1],counts[2]};
    if (badMips) --candidateCounts[1];
    if (badRate) {
        for (double rate : {std::numeric_limits<double>::quiet_NaN(),
                std::numeric_limits<double>::infinity(), -1.0, 0.0,
                2.0*double(std::numeric_limits<float>::max())}) {
            if (deck.setAudioDetailRangeMips16(minimum.data(),maximum.data(),counts,divisors,3,base,rate,7)) return 18;
            if (deck.installAudioDetail({{1,2,-1,1}},1,rate,7)) return 19;
        }
    }
    if (badLayout) {
        AudioDetailRangeLayout layout;
        for (size_t size : {size_t(std::numeric_limits<int32_t>::max())+1,
                           size_t(std::numeric_limits<uint32_t>::max())}) {
            if (audioDetailRangeLayout(size,size,layout)) return 20;
        }
        if (audioDetailRangeLayout(std::numeric_limits<uint32_t>::max(),1,layout)) return 21;
    }
    if (badRate || badLayout) --candidateCounts[1];
    const bool installed = deck.setAudioDetailRangeMips16(minimum.data(),maximum.data(),candidateCounts,divisors,3,base,1000,7);
    if (bytes) {
        if (!installed || deck.audioDetailSampleCount_ != base || deck.audioDetailSamplesPerSecond_ != 1000 || deck.audioDetailMipCount_ != 3) return 7;
        const size_t size = minimum.size()*sizeof(AudioEnvelopeSample);
        if (deck.audioDetailRangeOffset_ != minimum.size() || deck.audioDetailRangeLeafCount_ != 2048) return 16;
        if (deck.audioDetailBuffer_.length != size + 4096*sizeof(AudioEnvelopeSample)) return 8;
        for (size_t i = 0, offset = 0; i < 3; offset += counts[i], ++i) {
            if (deck.audioDetailMipOffsets_[i] != offset || deck.audioDetailMipCounts_[i] != counts[i] || deck.audioDetailMipDivisors_[i] != divisors[i]) return 9;
        }
        return std::fwrite(deck.audioDetailBuffer_.contents,1,deck.audioDetailBuffer_.length,stdout) == deck.audioDetailBuffer_.length ? 0 : 10;
    }
    if (installed || deck.audioDetailBuffer_ != previous || deck.audioDetailSampleCount_ != 1 || deck.audioDetailSamplesPerSecond_ != 150 || deck.audioDetailMipCount_ != 1 || deck.waveformRevision_.load() != revision) return 11;
    if (deck.audioDetailMipOffsets_ != previousOffsets || deck.audioDetailMipCounts_ != previousCounts || deck.audioDetailMipDivisors_ != previousDivisors || std::memcmp(previousBytes.data(),previous.contents,previousBytes.size()) != 0) return 15;
    if (deck.audioDetailRangeOffset_ != previousRangeOffset || deck.audioDetailRangeLeafCount_ != previousRangeLeafCount) return 17;
    if (fail && deck.error != -43) return 12;
    if (!fail && deck.error) return 13;
    if (staleMiddle && deck.renderGeneration_.loads != 4) return 14;
    return 0;
}}
"""


class NativeSignedUpload(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix='soundbox-signed-upload-test-')
        cls.addClassCleanup(cls.directory.cleanup)
        source = native_deck_source()
        preparation = (Path(__file__).parents[1] / 'native/deck/WaveformPreparation.h').read_text()
        helper_start = preparation.index('constexpr float kWaveformDisplayExponent')
        helper_end = preparation.index('static inline std::vector<uint8_t> threeBandOverviewPixels')
        helpers = preparation[helper_start:helper_end]
        divisors_start = source.index('constexpr std::array<uint32_t, 18> kAudioDetailMipDivisors')
        divisors_end = source.index('\n};', divisors_start) + 3
        helpers += source[divisors_start:divisors_end]
        sample_start = source.index('struct AudioEnvelopeSample {')
        sample = source[sample_start:source.index('\nstruct GridVertex {', sample_start)]
        sample += preparation[preparation.index('static inline bool audioDetailRangeLayout('):]
        method = '\n'.join(native_deck_method(name, as_member=True)
                           for name in ('setAudioDetailRangeMips16', 'installAudioDetail'))
        unit = Path(cls.directory.name) / 'upload.mm'
        observed, harness = WRAPPER.split('class UploadHarness {', 1)
        # Instrument the same generation reads in the extracted production
        # helper, including cancellation during index construction.
        sample = sample.replace('const std::atomic<uint64_t> &generation',
                                'ObservedGeneration &generation')
        unit.write_text(HEADERS + helpers + observed + sample
                        + 'class UploadHarness {' + harness + method + MAIN)
        cls.executable = unit.with_suffix('')
        subprocess.run(['clang++', '-O3', '-std=c++20', '-arch', 'arm64',
                        '-mmacosx-version-min=14.0', '-fobjc-arc',
                        '-framework', 'Foundation', str(unit), '-o', str(cls.executable)],
                       check=True, capture_output=True)

    def test_every_signed_value_and_mixed_mips_match_original_bytes(self):
        # Frozen before replacing vector+Metal copy with direct shared fill.
        # All65536 signed values plus independent mixed endpoints and mips1/2/3.
        payload = subprocess.check_output([str(self.executable), 'bytes'])
        import numpy as np

        self.assertEqual(len(payload), 961200 + 4096*8)
        original = payload[:961200]
        self.assertEqual(hashlib.sha256(original).hexdigest(),
                         'd4ed022760b83a255110bae633bde17475060a06e52670f096159305b3bed3c9')
        # Independently derive each heap node from its complete finest-cell
        # span. Do not repeat the production child-to-parent merge algorithm.
        dtype = np.dtype([('upper','<u2'),('lower','<u2'),('minimum','<i2'),('maximum','<i2')])
        fine = np.frombuffer(original, dtype=dtype, count=65536)
        tree = np.frombuffer(payload[961200:], dtype=dtype)
        for node in range(1,4096):
            depth = node.bit_length()-1
            block_span = 2048 >> depth
            begin = (node-(1 << depth))*block_span*32
            span = fine[begin:begin+block_span*32]
            for field in ('upper','lower','maximum'):
                self.assertEqual(tree[node][field],span[field].max(),(node,field))
            self.assertEqual(tree[node]['minimum'],span['minimum'].min(),node)

    def test_allocation_failure_preserves_previous_complete_surface(self):
        subprocess.run([str(self.executable), 'allocation-fail'], check=True, capture_output=True)

    def test_invalid_ranges_and_mip_descriptors_preserve_previous_surface(self):
        for failure in ('bad-range', 'bad-mips', 'bad-rate', 'bad-layout'):
            with self.subTest(failure=failure):
                subprocess.run([str(self.executable), failure], check=True, capture_output=True)

    def test_stale_start_middle_and_final_publication_preserve_previous_surface(self):
        for phase in ('stale-start', 'stale-middle', 'stale-tree', 'stale-final'):
            with self.subTest(phase=phase):
                subprocess.run([str(self.executable), phase], check=True, capture_output=True)
