#pragma once

#import <Foundation/Foundation.h>

// Adjacent C++ literals form one embedded Metal program, in dependency order.
// No runtime files or alternative shader definitions; keep fragment bytes exact.
static inline NSString *soundboxWaveformShaderSource() {
    return @""
#include "shaders/Types.h"
#include "shaders/Sampling.h"
#include "shaders/Palette.h"
#include "shaders/Attributes.h"
#include "shaders/Coverage.h"
#include "shaders/Waveform.h"
#include "shaders/Overlays.h"
    ;
}
