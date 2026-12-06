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
