"""Decode admission errors/retries without touching a live cloud provider."""
import errno
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class NativeCloudReadiness(unittest.TestCase):
    def test_bounded_auth_retries_cancellation_and_error_identity(self):
        root = Path(__file__).resolve().parents[1]
        program = r'''
#include "CloudReadiness.h"
#include <cassert>
#include <cstdio>
int main(int argc, char **argv) {
    if (argc == 2) {
        std::printf("%d\n", sbReadSourceByte(argv[1]));
        return 0;
    }
    const std::string cloud = "/Users/test/Library/CloudStorage/Provider/a.m4a";
    int reads = 0, waits = 0;
    auto waiting = [&] { ++waits; return true; };
    auto failed = [&] { ++reads; return ENEEDAUTH; };
    assert(sbCloudReadiness(cloud, failed, waiting) == ENEEDAUTH);
    assert(reads == 3 && waits == 2);
    reads = waits = 0;
    assert(sbCloudReadiness(cloud, [&] { return ++reads < 3 ? ENEEDAUTH : 0; }, waiting) == 0);
    assert(reads == 3 && waits == 2);
    reads = waits = 0;
    assert(sbCloudReadiness(cloud, failed, [&] { ++waits; return false; }) == ECANCELED);
    assert(reads == 1 && waits == 1);
    for (int error : {EACCES, ENOENT, EIO}) {
        reads = waits = 0;
        assert(sbCloudReadiness(cloud, [&] { ++reads; return error; }, waiting) == error);
        assert(reads == 1 && waits == 0);
    }
    reads = waits = 0;
    assert(sbCloudReadiness("/tmp/local.m4a", failed, waiting) == 0);
    assert(reads == 0 && waits == 0);
    assert(sbReadSourceByte("missing-fixture.m4a") == ENOENT);
}
'''
        with tempfile.TemporaryDirectory(prefix="sb-cloud-admission-") as area:
            source = Path(area) / "probe.cpp"
            binary = Path(area) / "probe"
            source.write_text(program)
            subprocess.run(["clang++", "-std=c++17", "-I", str(root / "native"),
                            str(source), "-o", str(binary)], check=True,
                           capture_output=True)
            subprocess.run([str(binary)], cwd=area, check=True)
            directory = Path(area)
            audio = directory/'regular.wav'
            payload = b'\x00generated source bytes'
            audio.write_bytes(payload)
            (directory/'empty.wav').touch()
            (directory/'folder.wav').mkdir()
            os.mkfifo(directory/'pipe.wav')
            (directory/'regular-alias.wav').symlink_to(audio)
            (directory/'empty-alias.wav').symlink_to(directory/'empty.wav')
            (directory/'pipe-alias.wav').symlink_to(directory/'pipe.wav')
            for name, expected in (
                    ('regular.wav', 0), ('empty.wav', 0),
                    ('regular-alias.wav', 0), ('empty-alias.wav', 0),
                    ('folder.wav', errno.EISDIR), ('pipe.wav', errno.EINVAL),
                    ('pipe-alias.wav', errno.EINVAL)):
                with self.subTest(source=name):
                    try:
                        result = subprocess.run([str(binary), str(directory/name)],
                            capture_output=True, text=True, timeout=3)
                    except subprocess.TimeoutExpired:
                        self.fail('Native readiness probe blocked on a nonregular source')
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(int(result.stdout), expected)
            self.assertEqual(audio.read_bytes(), payload)
            self.assertEqual((directory/'empty.wav').stat().st_size, 0)
