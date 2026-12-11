"""Run production red-reference math and cache ownership without a Metal device.

Anonymous signed/PWV5 values are a small real envelope excerpt, embedded so the
regression needs no music, cache, AppData, research artifacts, Qt or live services.
An independent float64 curve oracle checks the source-area density proxy; it is
not a physical luminance or perceptual-motion assertion. Native drawable suites
separately protect geometry, coverage and the complete scene.
"""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import numpy as np

from tests.support.native_source import waveform_shader, native_deck_source


ROOT = Path(__file__).resolve().parents[1]
ZOOMS = (24, 32, 48, 64, 92, 128, 184, 256, 384, 576, 864, 1152, 1500)
MINIMUM = (
    -798,7569,10435,11499,7700,5976,7059,14043,17082,5833,-1286,-7259,
    -10011,-9754,-8879,-7263,-10889,-18152,-23096,-23881,-19540,-7736,
    3612,8805,11269,10314,9355,6706,10215,20126,12803,145,-5581,-8279,
    -11829,-10989,-7813,-8919,-13236,-22187,-24297,-22106,-14105,-2724,
    6110,10945,11613,10239,7435,8375,15067,18712,6815,-2399,-7562,
    -10836,-10800,-10217,-8246,-11563,-19222,-22782,-23685,-20571,-8907,
    3569,8357,11303,11208,9231,6992,7632,15682,16574,5457,-2621,-8342,
    -10154,-13080,-14057,-10885,-7865,-9365,-18522,-21954,-22396,-12308,
    -4313,4203,8044,11027,11694,9775,4456,5101,10692)
MAXIMUM = (
    9008,11219,14799,14759,12769,9552,14133,21883,22080,17610,5716,-552,
    -6757,-7418,-6504,-5517,-5168,-11449,-18024,-19738,-8220,3491,8925,
    12330,13583,13430,12309,10017,20107,23092,20946,12513,-48,-4996,
    -7362,-6889,-5483,-6299,-8337,-13403,-22073,-14437,-3081,5849,11253,
    13084,13580,13346,10144,14874,22528,22810,18247,6593,-2365,-7905,
    -8709,-8068,-5248,-7034,-11527,-19248,-20962,-9383,3151,9211,11991,
    14942,14731,13436,10456,15740,22216,23723,16009,6226,-3085,-6295,
    -9056,-9505,-5036,-4169,-6625,-8830,-19094,-12717,-4493,4367,9115,
    11504,12781,12621,12923,9572,10442,17952)
HEIGHT = (
    10,8,13,7,14,7,12,15,8,11,8,13,10,3,13,9,12,12,6,14,12,7,13,13,
    13,12,8,14,16,15,13,8,15,16,10,15,14,17,16,3,18,14,9,16,11,15,
    17,5,15,15,16,16,5,14,4,12,7,5,7,3,3,2,4,2,2,3,4,3,4,6,5,6,4,8,
    3,6,6,8,5,4,7,3,4,3,6,3,3,5,5,3,2,6,3,3,3,6)


def _block(source, signature):
    start = source.index(signature)
    opening = source.index('{', start)
    end, depth = opening + 1, 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


def _cpp(source):
    """Keep authored float32 operations; replace Metal address/vector syntax."""
    source = re.sub(r'\bconstant\b', 'const', source)
    source = re.sub(r'\bdevice\b', '', source)
    source = re.sub(r'\bfloat([234])\s*\(', r'F\1(', source)
    return re.sub(r'(?<![\w.])(\d+\.\d+(?:e[+-]?\d+)?)(?![\w.])',
                  r'\1f', source, flags=re.I)


PRELUDE = r'''
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <algorithm>
#include <array>
#include <atomic>
#include <cassert>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <functional>
#include <iterator>
#include <memory>
#include <vector>
#include <simd/simd.h>
using uint=uint32_t;using ushort=uint16_t;
using float2=simd_float2;using float3=simd_float3;using float4=simd_float4;using int3=simd_int3;
float2 F2(float a){return {a,a};}float2 F2(float a,float b){return {a,b};}
float3 F3(float a){return {a,a,a};}float3 F3(float a,float b,float c){return {a,b,c};}
float4 F4(float a){return {a,a,a,a};}float4 F4(float a,float b,float c,float d){return {a,b,c,d};}
float4 F4(float2 a,float b,float c){return {a.x,a.y,b,c};}
template<class T>T min(T a,T b){return std::min(a,b);}
template<class T>T max(T a,T b){return std::max(a,b);}
float2 max(float2 a,float2 b){return {max(a.x,b.x),max(a.y,b.y)};}
float3 max(float3 a,float3 b){return {max(a.x,b.x),max(a.y,b.y),max(a.z,b.z)};}
float3 min(float3 a,float3 b){return {min(a.x,b.x),min(a.y,b.y),min(a.z,b.z)};}
template<class T>T clamp(T x,T a,T b){return min(max(x,a),b);}
float saturate(float x){return clamp(x,0.f,1.f);}
float3 saturate(float3 x){return min(max(x,F3(0)),F3(1));}
float4 mix(float4 a,float4 b,float t){return a+(b-a)*t;}
float3 mix(float3 a,float3 b,float t){return a+(b-a)*t;}
float3 pow(float3 a,float3 b){return {std::pow(a.x,b.x),std::pow(a.y,b.y),std::pow(a.z,b.z)};}
float3 select(float3 a,float3 b,int3 m){return {m.x?b.x:a.x,m.y?b.y:a.y,m.z?b.z:a.z};}
int3 isfinite(float3 a){return {std::isfinite(a.x),std::isfinite(a.y),std::isfinite(a.z)};}
bool all(int3 a){return a.x&&a.y&&a.z;}
constexpr unsigned kWaveMipLevels=32;
'''


MAIN = r'''
static Uniforms scene() {
    Uniforms u{};u.waveformMode=2;u.drawableScale=2;u.pixelsPerSecond=92;
    u.widthPoints=953;u.heightPoints=205;u.drawableWidthPixels=1906;
    u.audioDetailSampleCount=96;u.audioDetailSamplesPerSecond=1000;
    u.audioDetailMipCount=1;u.audioDetailMipCounts[0]=96;u.audioDetailMipDivisors[0]=1;
    u.sampleCount=96;u.samplesPerSecond=150;u.waveMipCount=1;u.waveMipCounts[0]=96;
    return u;
}
int main(int argc,const char**argv) { @autoreleasepool {
    assert(argc==2);auto u=scene();
    const float zooms[]={24,32,48,64,92,128,184,256,384,576,864,1152,1500};
    if(!strcmp(argv[1],"color")) {
        float a[4];while(fread(a,sizeof(float),4,stdin)==4) {
            const auto c=F3(a[0],a[1],a[2]);
            auto v=red_reference_scale_linear_foreground(c,c,a[3]);
            float result[]={v.x,v.y,v.z,red_reference_primary_weight(c)};
            fwrite(result,sizeof(float),4,stdout);
        }return 0;
    }
    if(!strcmp(argv[1],"main")) {
        for(float z:zooms)for(float x:{24.125f,36.5f,48.875f,60.25f}) {
            u.pixelsPerSecond=z;float footprint=1000.f/(z*2);
            auto e=footprint_envelope_tap(detail,0,96,1,0,x,footprint,0,0);
            auto gain=red_reference_area_gain(detail,u,0,x,footprint,e.minimum,e.maximum,1.f/152);
            printf("%.9g %.9g %.9g %.9g %.9g\n",z,x,e.minimum,e.maximum,gain);
        }return 0;
    }
    if(!strcmp(argv[1],"mini")) {
        for(float z:zooms)for(float x:{24.125f,36.5f,48.875f,60.25f}) {
            u.pixelsPerSecond=z;
            printf("%.9g %.9g %.9g\n",z,x,
                red_reference_overview_area_gain(wave,u,0,x,12.5f,1.f/22));
        }return 0;
    }
    if(!strcmp(argv[1],"guards")) {
        for(float z:zooms)for(uint mode:{0u,1u,2u,3u}) {
            u.pixelsPerSecond=z;u.waveformMode=mode;
            if(mode!=2||z>=128)assert(red_reference_area_gain(nullptr,u,0,32,20,-1,1,.01)==1);
        }
        u=scene();assert(red_reference_tap_count(32,.6f)==128);
        for(float bad:{0.f,-1.f,NAN,INFINITY})assert(red_reference_tap_count(bad,1)==0);
        assert(red_reference_tap_count(32.1f,.6f)==0);
        assert(red_reference_area_gain(nullptr,u,0,32,33,-1,1,.01)==1);
        u.audioDetailSampleCount=0;
        assert(red_reference_area_gain(nullptr,u,0,32,20,-1,1,.01)==1);
        u=scene();u.audioDetailMipDivisors[0]=0;
        assert(red_reference_area_gain(nullptr,u,0,32,20,-1,1,.01)==1);
        u=scene();u.sampleCount=0;
        assert(red_reference_overview_area_gain(nullptr,u,0,32,12,.01)==1);
        puts("guards pass");return 0;
    }
    assert(!strcmp(argv[1],"state"));
    RGBRedOverviewKey key;key.generation=7;
    NSObject* a=[NSObject new];NSObject* b=[NSObject new];
    key.wave=(id<MTLBuffer>)a;key.detail=(id<MTLBuffer>)b;
    key.uniforms=rgbRedOverviewUniforms(u);
    for(float z:zooms)for(uint mode:{0u,1u,2u,3u}) {
        auto changed=u;changed.pixelsPerSecond=z;changed.waveformMode=mode;
        changed.heightPoints=255;changed.currentSeconds=13;changed.currentMillis=13000;
        changed.waveCurrentIndex=1234;changed.audioDetailCurrentIndex=1234;
        changed.waveAttributeCurrentOffset=91;changed.frameTraceMarkerActive=1;
        auto other=key;other.uniforms=rgbRedOverviewUniforms(changed);
        assert(key.matches(other));
        assert(rgbRedMainHeightMatches(changed,u.heightPoints)==!(mode==2&&z<128));
        assert(rgbRedMainHeightMatches(changed,255));
    }
    for(unsigned field=0;field<10;++field) {
        auto other=key;
        switch(field) {
            case 0:++other.generation;break;
            case 1:other.wave=(id<MTLBuffer>)b;break;
            case 2:other.detail=(id<MTLBuffer>)a;break;
            case 3:++other.uniforms.drawableWidthPixels;break;
            case 4:other.uniforms.drawableScale=1;break;
            case 5:++other.uniforms.waveMipCounts[0];break;
            case 6:++other.uniforms.samplesPerSecond;break;
            case 7:++other.uniforms.audioDetailRangeOffset;break;
            case 8:++other.uniforms.audioDetailMipDivisors[0];break;
            case 9:++other.uniforms.durationSeconds;break;
        }assert(!key.matches(other));
    }
    assert(!rgbRedOverviewReusable({},key));
    auto frame=std::make_shared<RGBRedOverviewFrame>();frame->key=key;
    assert(!rgbRedOverviewReusable(frame,key));
    frame->committed=true;assert(rgbRedOverviewReusable(frame,key));
    frame->gpuStatus=1;assert(rgbRedOverviewReusable(frame,key));
    frame->gpuStatus=-1;assert(!rgbRedOverviewReusable(frame,key));
    frame->gpuStatus=1;auto obsolete=key;++obsolete.generation;
    assert(!rgbRedOverviewReusable(frame,obsolete));
    std::weak_ptr<RGBRedOverviewFrame> retired=frame;
    std::function<void()> completion=[owned=frame]{owned->gpuStatus=-1;};
    frame.reset();assert(!retired.expired());completion();completion={};
    assert(retired.expired());puts("state pass");
}}
'''


def _display(values, maximum):
    linear = np.abs(np.asarray(values, dtype=float)) / maximum
    return .84 * (linear + (1-linear) * (1-np.exp(-linear/(4/65535))) / 64)


def _bounds():
    raw = np.column_stack((MINIMUM, MAXIMUM))
    return np.rint(np.copysign(_display(raw, 32767)*32767, raw)).astype(np.int16)


def _program():
    source = native_deck_source()
    shader = waveform_shader(source)
    declarations = '\n'.join(_block(shader, 'struct '+name+' {')+';'
                             for name in ('Uniforms','WaveSample','AudioEnvelopeSample',
                                          'WaveTap','EnvelopeTap'))
    signatures = ('inline uint mip_divisor(', 'inline float4 cubic_bspline_weights(',
                  'inline WaveTap wave_tap(', 'inline uint detail_lod(',
                  'inline float4 envelope_extrema(', 'inline float4 finest_envelope_range(',
                  'inline EnvelopeTap footprint_envelope_tap(',
                  'inline float3 display_srgb_to_linear(',
                  'inline float3 linear_to_display_srgb(')
    functions = '\n'.join(_block(shader, name) for name in signatures)
    helper = shader[shader.index('constant uint kRedReferenceMaxTaps'):]
    helper = helper[:helper.index('inline WaveAttribute evaluate_wave_attribute(')]
    rows = ',\n'.join('{%d,%d,%d,%d}' % (max(0,int(b)*2),max(0,-int(a)*2),a,b)
                       for a,b in _bounds())
    heights = ',\n'.join('{%.9gf,1.f,0.f,0.f}' % h for h in _display(HEIGHT,31))
    fixtures = ('static const AudioEnvelopeSample detail[]={'+rows+'};\n'
                'static const WaveSample wave[]={'+heights+'};\n')
    return (PRELUDE+declarations+'\n#include "RGBRedOverviewState.h"\n'
            +_cpp(functions+helper)+fixtures+MAIN)


def _envelope_span(positions, footprint):
    """Exact piecewise-linear extrema, independently enumerating source knots."""
    bounds = _bounds().astype(float)/32767
    result = []
    radius = max(0.,footprint-1)/2
    for x in np.asarray(positions).ravel():
        left,right = max(0.,x-radius),min(95.,x+radius)
        points = np.r_[left,np.arange(np.ceil(left),np.floor(right)+1),right]
        lo = np.interp(points,np.arange(96),bounds[:,0]).min()
        hi = np.interp(points,np.arange(96),bounds[:,1]).max()
        result.append(hi-lo)
    return np.asarray(result)


def _mini_height(positions):
    """Cardinal cubic B-spline of the compact fixture, evaluated in float64."""
    positions = np.asarray(positions)
    knots = np.floor(positions).astype(int)
    t = positions-knots
    weights = np.stack(((1-t)**3,4-6*t*t+3*t**3,
                        1+3*t+3*t*t-3*t**3,t**3),axis=-1)/6
    indexes = np.clip(knots[...,None]+np.arange(-1,3),0,len(HEIGHT)-1)
    return (_display(HEIGHT,31)[indexes]*weights).sum(axis=-1)


class WaveformRedReference(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.area = tempfile.TemporaryDirectory(prefix='soundbox-red-reference-cpu-')
        cls.addClassCleanup(cls.area.cleanup)
        unit = Path(cls.area.name)/'reference.mm'
        cls.binary = unit.with_suffix('')
        unit.write_text(_program())
        subprocess.run(['clang++','-std=c++20','-O2','-fobjc-arc',
                        '-framework','Foundation','-I',str(ROOT/'native'),str(unit),
                        '-o',str(cls.binary)],check=True,capture_output=True,text=True)

    def execute(self, operation, payload=b''):
        return subprocess.run([str(self.binary),operation],input=payload,
                              check=True,capture_output=True,timeout=20).stdout

    def test_real_signed_excerpt_matches_independent_dense_reference_area(self):
        rows = np.loadtxt(self.execute('main').decode().splitlines())
        gains = []
        for zoom,x,lo,hi,gain in rows:
            if zoom>=128:
                self.assertEqual(gain,1)
                continue
            footprint = 1000/(2*zoom)
            positions = x+(np.arange(8192)+.5)/8192*footprint-footprint/2
            numerator = np.maximum(1/152,_envelope_span(positions,1000/256)).mean()
            expected = min(1.,numerator/max(1/152,hi-lo))
            self.assertAlmostEqual(gain,expected,delta=.004)
            self.assertGreaterEqual(gain,0)
            self.assertLessEqual(gain,1)
            gains.append(gain)
        self.assertLess(min(gains),.6,'fixture must exercise substantial density correction')

    def test_palette_identity_and_linear_hue_survive_red_only_dimming(self):
        palette = np.array([(r/7,g/7,b/7) for r in range(8)
                            for g in range(8) for b in range(8)],dtype=np.float32)
        for gain in (0.,.25,.75,1.):
            inputs = np.column_stack((palette,np.full(len(palette),gain))).astype('<f4')
            values = np.frombuffer(self.execute('color',inputs.tobytes()),dtype='<f4').reshape(-1,4)
            nonred = palette[:,0] <= np.maximum(palette[:,1],palette[:,2])
            np.testing.assert_array_equal(values[nonred,:3],palette[nonred])
            if gain==1:
                np.testing.assert_array_equal(values[:,:3],palette)
            decode = lambda c: np.where(c<=.04045,c/12.92,((c+.055)/1.055)**2.4)
            competing = np.maximum(palette[:,1],palette[:,2])
            weight = np.divide(np.maximum(0,palette[:,0]-competing),palette[:,0],
                               out=np.zeros(len(palette)),where=palette[:,0]>0)
            expected = decode(palette)*(1-weight[:,None]*(1-gain))
            np.testing.assert_allclose(decode(values[:,:3]),expected,atol=3e-7,rtol=3e-6)
            self.assertTrue((values[:,:3] <= palette+2e-7).all())

    def test_overview_is_independent_of_all_thirteen_main_zooms(self):
        rows = np.loadtxt(self.execute('mini').decode().splitlines()).reshape(13,4,3)
        np.testing.assert_array_equal(rows[:,:,2],np.broadcast_to(rows[0,:,2],(13,4)))
        self.assertTrue((rows[:,:,2]>=0).all())
        self.assertTrue((rows[:,:,2]<=1).all())
        self.assertLess(rows[:,:,2].min(),.99,'mini fixture must exercise the correction')
        # Integrate many independently reconstructed narrow footprints over
        # precisely the same wide source interval, retaining the original
        # miniature's eight midpoint samples within each footprint.
        midpoint = (np.arange(8)+.5)/8-.5
        for _,x,gain in rows[0]:
            current = _mini_height(x+midpoint*12.5).mean()
            centers = x+((np.arange(8192)+.5)/8192-.5)*12.5
            reference = _mini_height(centers[:,None]+midpoint*(150/256)).mean(axis=1)
            expected = min(1.,np.maximum(1/22,2*reference).mean()/max(1/22,2*current))
            self.assertAlmostEqual(gain,expected,delta=.002)

    def test_inward_blue_and_missing_or_unsupported_inputs_use_identity(self):
        self.assertEqual(self.execute('guards').decode().strip(),'guards pass')

    def test_height_source_geometry_failure_and_completion_lifetimes(self):
        self.assertEqual(self.execute('state').decode().strip(),'state pass')
