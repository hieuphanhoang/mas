# Pytest changes

Passed increased from 172 to 200 with the 28 Phase 4A packaging tests. Still one skip (native tmux, on Windows).
`test_fixture_schema_and_semantics` failed when the shell's folder used a lowercase drive letter (`d:`); it now
resolves its own path first.
The suite was run as four groups in parallel, each under 25s, instead of one 71s run.
