"""Native app-only packaging and preflight tests use disposable fixture bundles."""
from pathlib import Path
import json
import hashlib
import os
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

from scripts import package_macos as package


class MacosInstaller(unittest.TestCase):
    def setUp(self):
        self.area = tempfile.TemporaryDirectory(prefix='soundbox-installer-test-')
        self.addCleanup(self.area.cleanup)
        self.root = Path(self.area.name).resolve()
        self.app = self.root / 'source/Soundbox.app'
        (self.app / 'Contents/MacOS').mkdir(parents=True)
        self.executable = self.app / 'Contents/MacOS/Soundbox'
        self.executable.write_bytes(b'generated fixture executable')
        self.executable.chmod(0o755)
        self.info = dict(CFBundleIdentifier=package.BUNDLE_ID, CFBundleExecutable='Soundbox',
            CFBundleShortVersionString='1.0.0', CFBundleVersion='179', SoundboxBuildProfile='personal',
            SoundboxSourceRevision='a' * 40)
        self.info['SoundboxSourceDirty'] = False
        (self.app / 'Contents/Info.plist').write_bytes(plistlib.dumps(self.info))
        self.inspection=dict(source_sha256='b'*64,private_state_inventory=dict(
            format='soundbox-known-private-paths-v1',entries_checked=3,known_private_state_found=False))

    def test_installer_distribution_pins_native_platform_and_app_only_upgrade(self):
        doc = ET.fromstring(package.distribution('179'))
        self.assertEqual(doc.find('options').get('hostArchitectures'), 'arm64')
        self.assertEqual(doc.find('volume-check/allowed-os-versions/os-version').get('min'), '14.0')
        self.assertEqual(doc.find('domains').attrib,
            dict(enable_localSystem='true', enable_currentUserHome='false', enable_anywhere='false'))
        self.assertEqual(package.components(), [dict(RootRelativeBundlePath='Applications/Soundbox.app',
            BundleIsRelocatable=False, BundleIsVersionChecked=True, BundleHasStrictIdentifier=True,
            BundleOverwriteAction='upgrade')])
        self.assertNotIn('postinstall', package.PREINSTALL)
        self.assertNotIn('kill', package.PREINSTALL)
        self.assertIn('"${3:-}" != "/"', package.PREINSTALL)
        self.assertIn('not notarized', package.WELCOME)
        self.assertIn('Privacy &amp; Security', package.WELCOME)

    def test_only_internal_framework_links_are_admitted(self):
        (self.app / 'Contents/MacOS/link').symlink_to('Soundbox')
        self.assertEqual(package.manifest(self.app)['Contents/MacOS/link'], ['link', 'Soundbox'])
        (self.app / 'Contents/MacOS/link').unlink()
        (self.app / 'Contents/MacOS/link').symlink_to('/etc/passwd')
        with self.assertRaisesRegex(ValueError, 'escaping'):
            package.manifest(self.app)

    def test_wrong_identity_and_unsigned_inputs_are_refused(self):
        with mock.patch.object(package, 'run') as command:
            self.assertEqual(package.app_identity(self.app), self.info)
            command.assert_called_once_with(['/usr/bin/codesign', '--verify', '--deep', '--strict', self.app])
            self.info['CFBundleIdentifier'] = 'foreign.app'
            (self.app / 'Contents/Info.plist').write_bytes(plistlib.dumps(self.info))
            with self.assertRaisesRegex(ValueError, 'identity'):
                package.app_identity(self.app)

    def test_distributable_installer_refuses_dirty_or_unstamped_app(self):
        with mock.patch.object(package, 'run'):
            for value in (True, None, 0):
                with self.subTest(value=value):
                    self.info['SoundboxSourceDirty'] = value
                    (self.app / 'Contents/Info.plist').write_bytes(plistlib.dumps(
                        {key: item for key, item in self.info.items() if item is not None}))
                    with self.assertRaisesRegex(ValueError, 'identity'):
                        package.app_identity(self.app)
        with mock.patch.object(package, 'run', side_effect=subprocess.CalledProcessError(1, 'codesign')):
            with self.assertRaises(subprocess.CalledProcessError):
                package.app_identity(self.app)

    def test_existing_output_and_app_contained_output_are_not_overwritten(self):
        existing = self.root / package.ASSET_NAME; existing.write_bytes(b'previous package')
        with self.assertRaisesRegex(ValueError, 'fresh output'):
            package.build(self.app, existing)
        self.assertEqual(existing.read_bytes(), b'previous package')
        with self.assertRaisesRegex(ValueError, 'separate'):
            package.build(self.app, self.app / package.ASSET_NAME)

    def test_native_package_expands_to_one_app_and_keeps_recipient_files_outside(self):
        # Real pkgbuild/productbuild/expand, never Installer or /Applications.
        foreign = self.root / 'recipient/Library/Application Support/Soundbox/library.json'
        foreign.parent.mkdir(parents=True); foreign.write_bytes(b'curated fixture state')
        before = package.manifest(self.app)
        output = self.root / 'release' / package.ASSET_NAME
        native_run = package.run
        def command(args):
            if args[0] == '/usr/bin/codesign':
                return subprocess.CompletedProcess(args, 0, '', '')
            return native_run(args)
        with mock.patch.object(package, 'run', side_effect=command), mock.patch.object(package,
                'inspect_artifact', return_value=self.inspection), \
                mock.patch.object(package, 'source_fingerprint', return_value='b' * 64):
            receipt = package.build(self.app, output)
        self.assertEqual(package.manifest(self.app), before)
        self.assertEqual(foreign.read_bytes(), b'curated fixture state')
        self.assertEqual(receipt['package_sha256'], package.digest(output))
        self.assertEqual(receipt['payload_paths'], ['Applications/Soundbox.app'])
        self.assertFalse(receipt['recipient_data_included'])
        captured=receipt['recipient_data_check']
        self.assertFalse(captured['known_private_state_found'])
        self.assertEqual(captured['entries_checked'],len(before))
        self.assertEqual(captured['payload_manifest_sha256'],hashlib.sha256(
            json.dumps(before,sort_keys=True,separators=(',',':')).encode()).hexdigest())
        self.assertEqual(json.loads(output.with_suffix('.json').read_text()), receipt)
        expanded = self.root / 'independent-expanded'
        native_run(['/usr/sbin/pkgutil', '--expand-full', output, expanded])
        self.assertEqual(package.manifest(expanded / 'Soundbox-app.pkg/Payload/Applications/Soundbox.app'), before)
        scripts = expanded / 'Soundbox-app.pkg/Scripts'
        self.assertEqual(sorted(p.name for p in scripts.iterdir()), ['preinstall', 'soundbox-installer-preflight'])
        self.assertEqual((scripts / 'preinstall').read_text(), package.PREINSTALL)
        self.assertFalse(any(self.root.glob('release/soundbox-package-*')))

    def test_receipt_failure_preserves_a_replaced_published_output(self):
        output = self.root / 'release' / package.ASSET_NAME
        native_run = package.run; native_open = Path.open; native_link = os.link
        def command(args):
            if args[0] == '/usr/bin/codesign':
                return subprocess.CompletedProcess(args, 0, '', '')
            return native_run(args)
        def publish(source, destination):
            native_link(source, destination)
            destination.unlink(); destination.write_bytes(b'foreign replacement')
        def opening(path, *args, **kwargs):
            if path == output.with_suffix('.json') and args == ('x',):
                raise OSError('generated receipt failure')
            return native_open(path, *args, **kwargs)
        with mock.patch.object(package, 'run', side_effect=command), mock.patch.object(package,
                'inspect_artifact', return_value=self.inspection), \
                mock.patch.object(package, 'source_fingerprint', return_value='b' * 64), \
                mock.patch.object(os, 'link', side_effect=publish), mock.patch.object(Path, 'open', opening):
            with self.assertRaisesRegex(OSError, 'receipt failure'):
                package.build(self.app, output)
        self.assertEqual(output.read_bytes(), b'foreign replacement')
        self.assertFalse(output.with_suffix('.json').exists())

    def test_stale_app_fingerprint_is_refused_before_staging(self):
        output = self.root / 'release' / package.ASSET_NAME
        with mock.patch.object(package, 'app_identity', return_value=self.info), \
                mock.patch.object(package, 'inspect_artifact', return_value={'source_sha256': 'b' * 64}), \
                mock.patch.object(package, 'source_fingerprint', return_value='c' * 64), \
                mock.patch.object(package, 'run') as command:
            with self.assertRaisesRegex(ValueError, 'fingerprint differs'):
                package.build(self.app, output)
        command.assert_not_called()
        self.assertFalse(output.parent.exists())

    def test_missing_or_failed_private_inventory_is_refused_before_staging(self):
        output=self.root/'release'/package.ASSET_NAME
        for proof in (None,{},dict(format='wrong',entries_checked=3,known_private_state_found=False),
                      dict(format='soundbox-known-private-paths-v1',entries_checked=0,known_private_state_found=False),
                      dict(format='soundbox-known-private-paths-v1',entries_checked=3,known_private_state_found=True)):
            with self.subTest(proof=proof), \
                    mock.patch.object(package,'app_identity',return_value=self.info), \
                    mock.patch.object(package,'inspect_artifact',return_value=dict(source_sha256='b'*64,private_state_inventory=proof)), \
                    mock.patch.object(package,'source_fingerprint',return_value='b'*64), \
                    mock.patch.object(package,'run') as command:
                with self.assertRaisesRegex(ValueError,'private-state inventory'):
                    package.build(self.app,output)
                command.assert_not_called();self.assertFalse(output.parent.exists())

    def test_private_arrival_after_inspection_is_rejected_from_the_captured_payload(self):
        output=self.root/'release'/package.ASSET_NAME
        private=self.app/'Contents/Resources/rekordbox-metadata-authority.json'
        def inspected(*_args):
            self.assertFalse(private.exists())
            private.parent.mkdir(parents=True,exist_ok=True)
            private.write_bytes(b'GENERATED PRIVATE AUTHORITY SENTINEL')
            return self.inspection
        with mock.patch.object(package,'app_identity',return_value=self.info), \
                mock.patch.object(package,'inspect_artifact',side_effect=inspected), \
                mock.patch.object(package,'source_fingerprint',return_value='b'*64), \
                mock.patch.object(package,'run',side_effect=AssertionError('No copy before captured-payload privacy check')) as command:
            with self.assertRaisesRegex(ValueError,'Private state'):
                package.build(self.app,output)
            command.assert_not_called()
        self.assertEqual(private.read_bytes(),b'GENERATED PRIVATE AUTHORITY SENTINEL')
        self.assertFalse(output.exists());self.assertFalse(output.parent.exists())


class NativeInstallerPreflight(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.area = tempfile.TemporaryDirectory(prefix='soundbox-installer-preflight-test-')
        cls.root = Path(cls.area.name).resolve()
        cls.target = cls.root / 'target/Soundbox.app'
        cls.binary = cls.root / 'preflight'
        # A bounded owned PID list exercises real proc_pidpath on our generated
        # child; it never observes or controls the user's actual applications.
        wrapper = cls.root / 'fixture.c'
        wrapper.write_text(f'''#define SOUNDBOX_INSTALL_LOCATION {json.dumps(str(cls.target))}
#define SOUNDBOX_BUNDLE_ID "com.lowfreqlabs.soundbox.installer-fixture"
#define proc_listallpids fixture_listpids
#define main preflight_main
#include {json.dumps(str(package.PREFLIGHT_SOURCE))}
#undef main
#include <sys/wait.h>
static int fixture_pid;
static int second_pid;
int fixture_listpids(void *buffer, int bytes) {{
    int count = second_pid ? 2 : 1;
    if (!buffer) return count;
    if (bytes < count * (int)sizeof(pid_t)) return 0;
    ((pid_t *)buffer)[0] = fixture_pid ? fixture_pid : getpid();
    if (second_pid) ((pid_t *)buffer)[1] = second_pid;
    return count;
}}
int main(int argc, char **argv) {{
    if (argc == 3 && !strcmp(argv[1], "path"))
        return 1 + app_path_running(argv[2]);
    if (argc > 1 && !strcmp(argv[1], "zombie")) {{
        fixture_pid = fork();
        if (fixture_pid < 0) return 90;
        if (!fixture_pid) _exit(0);
        siginfo_t info = {{0}};
        if (waitid(P_PID, (id_t)fixture_pid, &info, WEXITED | WNOWAIT)) return 91;
        int result = preflight_main();
        if (waitpid(fixture_pid, NULL, 0) != fixture_pid) return 92;
        return result;
    }}
    fixture_pid = argc > 1 ? atoi(argv[1]) : 0;
    second_pid = argc > 2 ? atoi(argv[2]) : 0;
    return preflight_main();
}}
''')
        package.run(['/usr/bin/xcrun', 'clang', '-Wall', '-Wextra', '-Werror', wrapper,
                     '-framework', 'CoreFoundation', '-o', cls.binary])
        cls.fallback_binary = cls.root / 'fallback-preflight'
        fallback = cls.root / 'fallback-fixture.c'
        fallback.write_text(f'''#include <libproc.h>
#include <sys/sysctl.h>
#include <sys/proc.h>
#include <errno.h>
#include <string.h>
#include <unistd.h>
static int fixture_mode;
static pid_t fixture_pid;
static int fixture_listpids(void *buffer, int bytes) {{
    if (!buffer) return 1;
    if (bytes < (int)sizeof(pid_t)) return 0;
    ((pid_t *)buffer)[0] = fixture_pid; return 1;
}}
static int fixture_pidpath(int pid, void *buffer, uint32_t bytes) {{
    (void)pid; (void)buffer; (void)bytes; errno = EPERM; return 0;
}}
static int fixture_pidinfo(int pid, int flavor, uint64_t arg, void *buffer, int bytes) {{
    (void)pid; (void)flavor; (void)arg; (void)buffer; (void)bytes; errno = EPERM; return 0;
}}
static int fixture_sysctl(int *name, u_int length, void *out, size_t *size, void *value, size_t count) {{
    if (length != 4 || name[0] != CTL_KERN || name[1] != KERN_PROC
            || name[2] != KERN_PROC_PID || name[3] != fixture_pid
            || *size != sizeof(struct kinfo_proc) || value || count) {{ errno = EINVAL; return -1; }}
    if (fixture_mode == 4) {{ errno = EPERM; return -1; }}
    struct kinfo_proc info = {{0}};
    info.kp_proc.p_pid = fixture_pid + (fixture_mode == 2 ? 1 : 0);
    info.kp_proc.p_stat = fixture_mode == 1 ? SRUN : SZOMB;
    memcpy(out, &info, sizeof(info));
    *size = fixture_mode == 3 ? sizeof(info) - 1 : fixture_mode == 5 ? 0 : sizeof(info);
    return 0;
}}
#define SOUNDBOX_INSTALL_LOCATION {json.dumps(str(cls.target))}
#define SOUNDBOX_BUNDLE_ID "com.lowfreqlabs.soundbox.installer-fixture"
#define proc_listallpids fixture_listpids
#define proc_pidpath fixture_pidpath
#define proc_pidinfo fixture_pidinfo
#define sysctl fixture_sysctl
#define main preflight_main
#include {json.dumps(str(package.PREFLIGHT_SOURCE))}
#undef main
int main(int argc, char **argv) {{
    fixture_pid = getppid();
    fixture_mode = argc > 1 ? atoi(argv[1]) : 0;
    return preflight_main();
}}
''')
        package.run(['/usr/bin/xcrun', 'clang', '-Wall', '-Wextra', '-Werror', fallback,
                     '-framework', 'CoreFoundation', '-o', cls.fallback_binary])

    @classmethod
    def tearDownClass(cls):
        cls.area.cleanup()

    def tearDown(self):
        if self.target.is_symlink(): self.target.unlink()
        elif self.target.exists(): shutil.rmtree(self.target)

    def fixture_bundle(self, root):
        (root / 'Contents/MacOS').mkdir(parents=True)
        (root / 'Contents/Info.plist').write_bytes(plistlib.dumps(
            {'CFBundleIdentifier': 'com.lowfreqlabs.soundbox.installer-fixture'}))
        return root

    def check(self, pid=None):
        return subprocess.run([str(self.binary), *([str(pid)] if pid else [])], capture_output=True, text=True)

    def test_missing_or_correct_existing_app_is_safe(self):
        self.assertEqual(self.check().returncode, 0)
        self.fixture_bundle(self.target)
        self.assertEqual(self.check().returncode, 0)

    def test_owned_kernel_zombie_does_not_block_installation(self):
        result = self.check('zombie')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_uninspectable_pid_requires_exact_complete_kernel_zombie_proof(self):
        # The bounded PID is this live test process; no real application is
        # inspected. Synthetic kernel replies isolate every fallback condition.
        for mode in range(6):
            with self.subTest(mode=mode):
                result = subprocess.run([str(self.fallback_binary), str(mode)],
                                        capture_output=True, text=True)
                if mode == 0:
                    self.assertEqual(result.returncode, 0, result.stderr)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('Could not prove Soundbox', result.stderr)
                    self.assertIn('process information', result.stderr)
                    self.assertNotIn('Quit Soundbox normally', result.stderr)
    def test_existing_foreign_app_or_symlink_is_refused(self):
        self.fixture_bundle(self.target)
        (self.target / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': 'foreign'}))
        self.assertNotEqual(self.check().returncode, 0)
        shutil.rmtree(self.target)
        other = self.root / 'other'; other.mkdir(exist_ok=True); self.target.symlink_to(other)
        self.assertNotEqual(self.check().returncode, 0)

    def test_existing_bundle_requires_its_own_contents_and_plist(self):
        other = self.fixture_bundle(self.root / 'Separate.app')
        self.target.mkdir(parents=True, exist_ok=True)
        contents = self.target / 'Contents'
        contents.symlink_to(other / 'Contents')
        self.assertNotEqual(self.check().returncode, 0)
        contents.unlink()
        contents.mkdir()
        (contents / 'Info.plist').symlink_to(other / 'Contents/Info.plist')
        self.assertNotEqual(self.check().returncode, 0)

    def test_owned_renamed_bundle_native_helper_requires_normal_quit(self):
        app = self.fixture_bundle(self.root / 'Renamed Fixture.app')
        helper = app / 'Contents/Frameworks/generated-helper'
        helper.parent.mkdir()
        source = self.root / 'generated-helper.c'
        source.write_text('#include <stdio.h>\n#include <unistd.h>\nint main(void) { puts("ready"); fflush(stdout); sleep(30); return 0; }\n')
        package.run(['/usr/bin/xcrun', 'clang', source, '-o', helper])
        process = subprocess.Popen([str(helper)], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(process.stdout.readline(), 'ready\n')
            # The child's handshake follows exec; a kernel read binds the
            # executable rather than trusting the easily forged process name.
            result = self.check(process.pid)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Quit Soundbox normally', result.stderr)
            unrelated = self.root / 'Other.app/Contents/MacOS/other-helper'
            unrelated.parent.mkdir(parents=True)
            shutil.copy2(helper, unrelated)
            with subprocess.Popen([str(unrelated)], stdout=subprocess.PIPE, text=True) as other:
                try:
                    self.assertEqual(other.stdout.readline(), 'ready\n')
                    for first, second in ((other, process), (process, other)):
                        result = subprocess.run([self.binary, str(first.pid), str(second.pid)],
                                                capture_output=True, text=True)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn('Quit Soundbox normally and wait', result.stderr)
                finally:
                    other.terminate()
            metadata = app / 'Contents/Info.plist'
            original = metadata.rename(app / 'original.plist')
            metadata.symlink_to(original)
            result = self.check(process.pid)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Could not prove Soundbox', result.stderr)
            self.assertIn('another app', result.stderr)
            self.assertNotIn('Quit Soundbox normally', result.stderr)
            metadata.unlink()
            metadata.write_bytes(plistlib.dumps({'CFBundleIdentifier': 'foreign'}))
            result = self.check(process.pid)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIsNone(process.poll())
        finally:
            process.terminate(); process.wait(timeout=5)
            process.stdout.close()

    def test_nested_helper_preserves_unknown_ancestors_unless_an_identity_matches(self):
        outer = self.fixture_bundle(self.root / 'Outer.app')
        inner = self.fixture_bundle(outer / 'Contents/Frameworks/Inner.app')
        helper = inner / 'Contents/MacOS/generated-helper'
        contents = outer / 'Contents'
        contents.rename(outer / 'linked')
        contents.symlink_to(outer / 'linked')
        foreign = plistlib.dumps({'CFBundleIdentifier': 'foreign'})

        def identity():
            # The fixture offsets the signed tri-state for process exit.
            return subprocess.run([self.binary, 'path', helper]).returncode - 1

        self.assertEqual(identity(), 1)
        (inner / 'Contents/Info.plist').write_bytes(foreign)
        self.assertEqual(identity(), -1)
        contents.unlink()
        (outer / 'linked').rename(contents)
        self.assertEqual(identity(), 1)
        (outer / 'Contents/Info.plist').write_bytes(foreign)
        self.assertEqual(identity(), 0)
        (inner / 'Contents/Info.plist').unlink()
        self.assertEqual(identity(), -1)

    def test_running_renamed_main_with_missing_info_fails_closed(self):
        app = self.fixture_bundle(self.root / 'MissingMetadata.app')
        helper = app / 'Contents/MacOS/Soundbox'
        source = self.root / 'generated-missing-info.c'
        source.write_text('#include <stdio.h>\n#include <unistd.h>\nint main(void) { puts("ready"); fflush(stdout); sleep(30); return 0; }\n')
        package.run(['/usr/bin/xcrun', 'clang', source, '-o', helper])
        process = subprocess.Popen([str(helper)], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(process.stdout.readline(), 'ready\n')
            (app / 'Contents/Info.plist').unlink()
            result = self.check(process.pid)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Could not prove Soundbox', result.stderr)
            self.assertIsNone(process.poll())
        finally:
            process.terminate(); process.wait(timeout=5)
            process.stdout.close()
