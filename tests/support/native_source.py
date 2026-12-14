"""Read authored native sources for source contracts and numerical oracles."""
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / 'native'


def _embedded_shader(path: Path) -> str:
    """Expand only the compile-time shader fragments, in authored include order."""
    source = path.read_text()
    return re.sub(r'^#include "(shaders/[^"\n]+)"$',
                  lambda match: (NATIVE / match[1]).read_text(), source, flags=re.M)


def native_deck_source() -> str:
    """Actual host definitions/layouts and embedded shader, without expanding host include directives.

    Source contracts read all independently compiled deck units. Numerical wrappers
    extract the same production definitions; no reconstructed legacy class is used.
    """
    cmake = (NATIVE / 'CMakeLists.txt').read_text()
    sources = cmake.split('add_library(soundbox_deck SHARED', 1)[1].split(')', 1)[0]
    units = re.findall(r'^\s+(\S+\.mm)$', sources, flags=re.M)
    if not units or len(units) != len(set(units)):
        raise ValueError('Expected distinct production deck compilation units')
    headers = ('WaveformTypes.h', 'WaveformPreparation.h', 'WaveformPresentation.h',
               'WaveformFrame.h', 'FrameTrace.h', 'AudioRing.h')
    return '\n'.join([
        (NATIVE / 'deck/Deck.h').read_text(),
        *((NATIVE / 'deck' / name).read_text() for name in headers),
        *((NATIVE / name).read_text() for name in units),
        _embedded_shader(NATIVE / 'WaveformShader.h'),
    ])


def native_deck_method(name: str, *, as_member: bool = False) -> str:
    """Extract one real method; fake-Metal harnesses can use its member declaration.

    For a harness, the authored declaration supplies static/default arguments and
    the compiled out-of-class definition supplies the unchanged body.
    """
    source = native_deck_source()
    match = re.search(r'^[^\n]+\bSBDeck::' + re.escape(name) + r'\(', source, re.M)
    if match is None:
        raise ValueError(f'Missing production deck method: {name}')
    opening = source.index('{', match.start())
    end = source.index('\n}', opening) + 2
    if not as_member:
        return source[match.start():end]
    declarations = (NATIVE / 'deck/Deck.h').read_text()
    declaration = re.search(r'^    [^\n]+\b' + re.escape(name) + r'\([^;]*;',
                            declarations, re.M)
    if declaration is None:
        raise ValueError(f'Missing production deck declaration: {name}')
    return declaration[0].rstrip(';') + ' ' + source[opening:end]


def native_render_path() -> str:
    """All authored frame stages, excluding diagnostic file output/lifecycle code."""
    return '\n'.join(native_deck_method(name) for name in (
        'draw', 'captureWaveformFrame', 'setUniformPosition', 'prepareOverlayBuffer',
        'prepareRedOverview', 'reserveFrameTrace', 'prepareWaveformAttributes',
        'encodeWaveformFrame', 'drawPlayhead', 'encodeFrameTrace',
        'submitWaveformFrame', 'postponePausedDisplay'))


def waveform_shader(source: str) -> str:
    """Concatenate the same adjacent raw literals compiled into the NSString."""
    fragments = re.findall(r'R"METAL\((.*?)\)METAL"', source, flags=re.S)
    if not fragments:
        raise ValueError('Expected embedded waveform shader literals')
    return ''.join(fragments)
