# USB write isolation — review proposal

The November28 defect pass repairs bounded catalog/conversion/controller
defects locally in [the review](reentry-review-2026-11-28.md). Its November28 full
gate was incomplete after a native test-worker crash; [HANDOFF](HANDOFF.md) owns
later validation and installed status. GAP-001 and broader GAP-002
remain open. The [filesystem evidence](rc-write-ledger.md#november28-filesystem-primitive-recheck)
did not establish a complete preservation protocol using the current ordinary
mounted-volume APIs. This proposal is a possible next direction, not an approved
implementation or a claim that the races are fixed. Rust migration remains deferred.

## Current exploration scope

December1: Sonny approved exploring the one-time helper proposal. This authorizes
local design and reversible preparation, not administrator installation, service
registration or physical-device experiments. The current product remains app-only
until a concrete replacement is reviewed and accepted. Preserve FAT32/exFAT and
all existing preservation oracles. macOS26 and27 are Sonny's manual test matrix;
the first tester's actual macOS/rekordbox versions remain TBD.

## Installation decision

The current [installer](macos-installer.md) is app-only. Stronger exclusion may
require an administrator-installed, root-owned helper and a controlled mount
lifecycle. Whether that extra installation requirement is acceptable is a product
constraint Sonny must choose before adopting this architecture. Preserve current
FAT32/exFAT support and safety contracts while the proposal is unaccepted.

## Why ordinary file changes do not complete the fix

An exclusive create protects an absent name but exposes a partially copied file.
Preparing a complete catalog elsewhere still needs safe final publication.
Observed exFAT cannot supply the required exclusive rename/swap/link primitives.
Moving an occupied public name into a private claim can capture a newly arriving
foreign entity; checking afterward preserves bytes but has already displaced it.
Restoration and final unlink have the same name-versus-entity boundary. Open
descriptors and exclusive flock did not exclude another normal process in the
generated filesystem tests. Accepting incomplete catalogs alone is insufficient.

## Candidate: an enforced write lease

Prototype the exclusion mechanism before designing a general privileged service.
The candidate mechanism is a normal, non-forced unmount followed by a controlled
mount with permissions that permit only the helper to mutate the filesystem.
This is a hypothesis to prove on private FAT32/exFAT images. Do not infer effective
exclusion from ownership flags, a successful mount, advisory locks or a Disk
Arbitration claim. Existing writable descriptors/mappings must prevent acquisition
or otherwise be demonstrably invalidated before any mutation. Ordinary user
processes must then be unable to create, replace, edit, rename or unlink public
catalog/media paths and private transaction paths.

The lease would cover capture/revalidation, publication, readback, rollback and
retirement, followed by restoration of the ordinary mount permissions. Under a
proved lease, one serialized helper writer can retain atomic catalog replacement
while excluding the foreign arrivals that invalidate current path checks. Trusted
kernel/root activity is outside the unprivileged-writer exclusion claim.

Before acquisition, drain actual device workers and accepted saves for both
logical roles on the same mount. A busy target, open playback handle or refused
normal unmount must abort cleanly; no force-unmount or automatic app/deck control.
After remount, freshly verify physical USB/BSD/volume identity, source separation,
role/firmware markers and current catalog bytes. A controlled remount needs an
explicit coordinator handoff; stale mount tokens never become valid by equality
of names alone. Preserve navigation/drafts and independent desktop playback.

## Required security boundary

- Keep helper executables, service configuration and recovery authority in
  administrator-owned locations. A user-writable app bundle cannot be the
  executable root of a privileged service. Validate client signing identity,
  audit user/session and protocol version; signing alone never grants arbitrary IO.
- Admit one exact transaction and verified physical target with a bounded lease
  capability. Independently enforce target/source separation, allowed namespace,
  normalized aliases, parent identities, expected inputs and transaction state.
  Exclude internal/system volumes and arbitrary caller-supplied filesystem roots.
- CDJ scope remains PIONEER, Contents and .soundbox-cdj, including the separately
  admitted iPod USB role. Stock/Rockbox namespaces and native Mac source SQL keep
  their existing independent authorities. No generic shell, arbitrary path copy,
  format/erase, Keychain or account API belongs to this helper.
- Pass already admitted regular-file descriptors and explicit byte contracts.
  Parse/render untrusted catalogs on the unprivileged side where possible. Bound
  payloads/resources and independently validate every privileged destination.
- Keep private receipts tied to the actual user, volume, operation and fresh
  observations. Retain only affected in-flight recovery and compact completion
  receipts, never whole-device/media backups. Unknown state remains preserved.

## Crash and compatibility gates

Helper/client crash, disconnect, sleep, cancellation and restart must retain an
honest transaction state and restore normal access only at a verified boundary.
A failed permission/mount restoration needs actionable recovery; it cannot strand
the user's volume silently. After a normal external remount/export, reacquire and
reobserve independently. A newer coherent rekordbox export must never receive
an old rollback. Another root service or an unexpected surviving writer invalidates
the exclusion claim and requires a safe failure.

The app-only path remains the current product until a replacement is accepted.
Do not add an administrator prompt to every ordinary export or silently introduce
new source/version authority. Installer/updater/service ownership, removal and
recovery need their own review. Personal/public composition must declare the
component explicitly; user settings/environment cannot provision privilege.

## Proof before implementation acceptance

1. On disposable real FAT32/exFAT images, acquire the proposed lease while normal
   unprivileged child processes attempt every conflicting operation. Verify actual
   denied mutations and unchanged bytes/entities. Include pre-existing writable
   descriptors, mmap, cwd/directory handles and busy/unmount refusal.
2. Run the existing uncontended Export/Delete/settings/rollback positives and both
   final-boundary survivor probes under that lease. Include equal-byte replacements,
   parent/remount changes and process loss at every lease/receipt transition.
3. Test client/service authentication and malicious requests against allowed roots,
   symlinks, cross-volume paths, oversized payloads and stale capabilities. The
   helper must retain its limits even with a compromised unprivileged client.
4. Prove automatic recovery/permission restoration after every failure, preserving
   newer external exports and all unrelated files. Measure capture-to-completion,
   GUI interaction and complete first-frame behavior on identical inputs.
5. Review the concrete installer/helper and obtain explicit administrator-install
   scope before any privileged installation or physical-device acceptance. Current
   approval covers local design/testing, not a root service or device experiment.

A failure at the first exclusion proof rejects the mechanism. The current API
limitation remains an open blocker rather than a reason to weaken preservation
assertions or silently remove exFAT compatibility.

## December1 feasibility review

Apple's [SMAppService registration](https://developer.apple.com/documentation/servicemanagement/smappservice/register())
supports this class of background service from macOS13. LaunchDaemons need
administrator approval and users can disable them. A [package example](https://developer.apple.com/documentation/servicemanagement/updating-your-app-package-installer-to-use-the-new-service-management-api)
uses a signed companion bundle under `/Library/Application Support`. This is a
packaging route to investigate, not proof that a user-writable SoundBox bundle is
an acceptable privileged executable. The existing local signing/ad-hoc fallback
cannot silently become the helper's client identity contract. Plan stable signing,
root-owned installed files, upgrades, disablement and removal together. Do not
promise that permission survives every future signing/installation change.

Apple exposes [XPC signing requirements](https://developer.apple.com/documentation/foundation/nsxpcconnection/setcodesigningrequirement(_:))
and [peer audit-session information](https://developer.apple.com/documentation/xpc/xpc_connection_get_asid(_:)).
Authenticate both directions and pin the actual user/session; independent bounded
target/namespace/descriptor checks remain necessary after authentication.

The [published FAT mount utility](https://raw.githubusercontent.com/apple-oss-distributions/msdosfs/main/mount_msdos.tproj/mount_msdos.c)
uses explicit `-u`, `-g` and `-m` arguments and enables unknown permissions when
none are supplied. `-m` expresses permitted bits, not an exclusion umask. The
installed Apple `mount_exfat(8)` manual describes the same option family and
default `noowners`. [DADiskMountWithArguments](https://developer.apple.com/documentation/diskarbitration/dadiskmountwitharguments(_:_:_:_:_:_:))
passes options through `mount -o`; it does not establish an equivalent uid/gid/mask
route. Verify the exact current driver invocation on each OS/filesystem rather
than treating reported mount flags as enforcement.

A protected root-owned parent outside the mounted filesystem may provide an
additional traversal boundary. This is an unproved candidate, not exclusion
evidence: mounting covers the mountpoint directory, and retained descriptors,
alternate mounts and raw access still need explicit controls. Normal unmount
must refuse busy targets; force is excluded. Disk Arbitration claims alone do not
establish filesystem write denial.

`DeviceSessionIdentity` creates fresh default epochs during ordinary observations;
the coordinator intentionally preserves a matching known token/library session.
A controlled remount must explicitly retire that attachment after its workers
join, then observe a new identity and capture a new plan. Existing
`disconnect`/`observe` operations provide that distinction. Changing ordinary poll
equality to every freshly generated epoch would instead revoke valid commands.
Never transplant an old plan to a new private mount or revive it because UUID,
inode or `st_dev` happens to match an earlier attachment.

## First experiment to make reviewable

Prepare a one-shot disposable-image experiment before a persistent service.
Its later execution needs separate administrator scope; this exploration has
registered no service and made no privileged mount or device changes.

| Stage | Exact input/action | Required result |
| --- | --- | --- |
| Setup | Fresh private FAT32 and exFAT images; recorded image, backing-file and block-device identities; no selectable physical target | Only owned image entities can enter the experiment |
| Ordinary access | Independent normal-user writer; known fixtures in PIONEER, Contents and transaction paths | Mutations succeed before acquisition; byte/entity baseline recorded |
| Busy acquisition | Existing writable/read-only files, mmap, cwd/directory and raw-device handles | Normal unmount refuses or their inability to mutate after acquisition is actually proved |
| Acquire | Normal unmount, exact driver arguments and protected external parent; fresh volume/device/source checks | Exact identities retained; successful privileged positive write plus denied ordinary-user mutations |
| Exclusion | Create, edit, replace, rename and unlink all public/transaction fixtures; try alternate mounts and any available raw handles | Every conflicting ordinary writer fails; original bytes/entities remain exact |
| Release/recovery | Cancel, broker/client exit, disconnect and each permission-restoration transition | Honest bounded recovery and restored ordinary access; no unrelated-volume action |

Root-protect the image backing file and its ancestry from creation; otherwise an
ordinary backing-file writer tests an image-specific route absent from the claimed
filesystem boundary. Test raw block access independently. No synthetic fake-backend
success can pass this mechanism gate. A surviving writer rejects the candidate;
only then, after both real filesystems pass, evaluate existing exporter positives,
survivor probes, bounded IPC and a concrete installer. Keep this experiment's
authority separate from actual USBs, source music/native DBs and service deployment.
