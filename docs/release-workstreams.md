# Collaboration for authorized work

There is no standing work queue. Build 191 is the baseline; Sonny chooses new work.

For an authorized change, a coordinator defines its concrete scope and reserves
exact files. Implementation and independent validation use separate agents when
release work is parallelized. Shared-file edits do not overlap. Validators report
actual coverage, failures and limitations against exact source inputs.

The coordinator integrates the change, runs the required checks and owns any
explicitly authorized commit, push, package or guarded installation. Workers do
not operate real apps, native sources or devices unless the current scope permits it.

Use [the release checks](test-release-gate.md) and [runtime contracts](runtime-contracts.md).
This process creates no feature commitments, proactive audits or future assignments.
