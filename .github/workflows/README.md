# Workflows

`pull-request.yml` runs SoundBox portable regressions for PRs targeting main.
The hosted Linux job uses read-only repository access and Python 3.14 with the
standard library. It checks layout, audit isolation, syntax, device ownership,
export sessions and state publication paths. It provides no macOS release evidence.

`validation.yml` is an explicitly dispatched complete macOS release check.
Only use trusted, reviewed revisions on an isolated runner. Never route a public
pull request directly to a runner holding protected fixtures.
It requires the `soundbox-offline` runner label and provisioned environment paths.
It runs `./check.sh --render` and verifies the exact inputs.
Results and JUnit remain under `build/check` on the runner.
See [release provisioning](../../docs/test-release-gate.md).
