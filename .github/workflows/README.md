# Workflows

`validation.yml` is an explicitly dispatched complete macOS release check.
It requires the `soundbox-offline` runner label and provisioned environment paths.
It runs `./check.sh --render`; local and CI checks have identical coverage.
Results and JUnit remain on the runner under `build/check`; private payloads are not uploaded.
See [release provisioning](../../docs/test-release-gate.md).
