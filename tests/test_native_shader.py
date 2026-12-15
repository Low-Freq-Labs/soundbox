"""Verify the compiler consumes the shader bytes exercised by numerical tests.

Runtime behavior belongs to compiled numerical and native drawable checks.
Shader spelling, helper names and implementation choices are not test oracles.
"""
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.support.native_source import native_deck_source, waveform_shader


class NativeWaveformShader(unittest.TestCase):
    def test_compiled_embedded_program_matches_the_oracle_source_bytes(self):
        # Exercise the real Objective-C++ include/adjacent-literal boundary,
        # rather than assuming our source loader sees the compiled NSString.
        root = Path(__file__).parents[1]
        with tempfile.TemporaryDirectory(prefix='soundbox-embedded-metal-') as area:
            unit = Path(area) / 'embedded.mm'
            binary = unit.with_suffix('')
            unit.write_text('''#include "WaveformShader.h"
#include <cstdio>
int main() { @autoreleasepool {
    NSData *bytes = [soundboxWaveformShaderSource() dataUsingEncoding:NSUTF8StringEncoding];
    return std::fwrite(bytes.bytes, 1, bytes.length, stdout) == bytes.length ? 0 : 1;
}}
''')
            subprocess.run(['clang++', '-std=c++20', '-fobjc-arc', '-framework', 'Foundation',
                            '-I', str(root / 'native'), str(unit), '-o', str(binary)],
                           check=True, capture_output=True, text=True)
            actual = subprocess.check_output([str(binary)])
        self.assertEqual(actual, waveform_shader(native_deck_source()).encode())
