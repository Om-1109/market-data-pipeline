# Bug log

Every meaningful bug gets an entry. Template:

```markdown
## BUG-NNN: short title
- **Found:** date, stage, how (test, sanitizer, fuzzer, review, ...)
- **Symptom:** what went wrong, observably
- **Root cause:** why it happened
- **Fix:** what changed (commit)
- **Regression test:** the test that now guards against it
```

No bugs yet.

## Environment issues (not project bugs)

- **ENV-001 (Stage 0):** Clang sanitizer builds failed to link
  (`cannot find libclang_rt.asan-x86_64.a`). Cause: Ubuntu packages Clang's
  sanitizer runtimes separately in `libclang-rt-<N>-dev`. Fix: install that
  package; added to README prerequisites and CI.
- **ENV-002 (Phase 1, Step 1):** the only CI run so far (2026-12-06) failed in the
  lint job; the 8 build jobs passed. Cause: CI's clang-tidy 21 has a check that
  version 18, used to write the code, did not report:
  `portability-avoid-pragma-once`. `.clang-tidy` enables all of `portability-*` as
  errors, so the new check failed the job. Fix: that one check is disabled in
  `.clang-tidy`, with the reason.
