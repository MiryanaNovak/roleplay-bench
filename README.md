# RPBench 0.1 — offline experiment ledger

Python 3.10+ and PyYAML. Run from this directory. No API credentials, network usage or inference charges. Example responses and grades are fixtures.

## First run on Linux

    python3 -m venv .venv
    source .venv/bin/activate
    python -m pip install -r requirements.txt
    python -m unittest -v
    python bench.py plan examples/pilot.yaml
    python bench.py matrix pilot
    python bench.py status pilot --filter missing

In a fresh database sample 1 is the first appointment test. Confirm this in status before importing any response.

    python bench.py record 1 examples/reply.json
    python bench.py status pilot --filter ungraded
    python bench.py grade pilot 1 examples/reviewer.yaml examples/grade.yaml
    python bench.py matrix pilot --evaluator examples/reviewer.yaml
    python bench.py history 1

Change a mark in a copy of the grade file and run grade again with that file. History retains both judgements. Each cell counts distinct graded samples, completed samples and planned samples. A grade containing inconclusive marks counts as reviewed. Status lists the latest attempt and number of matching grades. No judgement is selected as authoritative.

## Plans and revisions

Use --db PATH before the command to select another database. Default is bench.sqlite in your current directory. Use plans to list frozen plans and manifest NAME to recover definitions as JSON. Edit a copy of examples/pilot.yaml and change name for each new plan. Reimporting an unchanged plan is safe. Changes to existing plan names are rejected.

All inputs must be inline JSON-compatible YAML with unique string keys. Quote timestamps, dates and words such as yes or no. File paths in inputs are literal strings. Include the full effective prompts, resolved persona, model settings and builder version when relevant. Never put API keys or auth headers in the files. Data is stored locally in plaintext.

By default the planner crosses every scenario with every configuration. For selected pairs add a top-level field like

    pairs:
      - [appointment, baseline]
      - [private_thought, reminder]

Each distinct combination of input content, config content, pool and repetition index has one sample ID in this database. Names are labels. Mapping order does not affect identity. Use lists for order-sensitive data. Duplicate effective combinations within a plan are rejected. Increase repetitions in a new plan to reuse existing replies and request additional samples. Set a new top-level pool string for fresh independent samples. Shared samples must be counted only once across experiments.

A rubric-only edit under a new plan name reuses results and tracks the new grades separately. Use the same assertion IDs in marks as in the rubric. Each value must be pass, fail or inconclusive. Additional evidence can go in the grade file. Reviewer identity includes the entire evaluator file, which must have an id. Include judge settings and instructions if importing external evaluations.

## Failures and recovery

record imports a file byte for byte. Supply a complete sanitized request/response envelope if you need both. Use --state error for technical failures or --state unknown for an uncertain remote outcome. Status can filter missing, error, unknown and ungraded separately. Reconcile unknown calls manually before recording another attempt. The first result closes a sample even for a refusal or a truncated reply. Check the sample ID carefully. A duplicate completion is rejected, so keep external source files until verified. History shows a UTF-8 preview of raw data with replacement for invalid bytes.

    python bench.py check
    python bench.py backup /path/to/new-backup.sqlite
    python bench.py --db /path/to/new-backup.sqlite check

Use an existing destination directory and a fresh filename. Schedule backups on separate storage. To restore, copy a verified standalone backup to a fresh local path with no existing database or sidecars and select it with --db. Avoid copying a live database directly. Check validates SQLite integrity, foreign keys and definition digests. It cannot recover lost hardware or verify that imported text was correct.

Scope: manual imports and grading, explicit plans, local SQLite. No API runner, automatic judge, reference resolver, statistical analysis, GUI or scheduled backups yet.
