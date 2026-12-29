# RPBench 0.5 — reusable experiment definitions

Python 3.10+ and PyYAML. From 0.4, update bench.py and add modules.py, experiments/, configurations/, scenarios/, prompts/ and test_modules.py. Merge any local changes before replacing files. Keep your database and .env. No schema change or additional package. Run commands from the same directory as before, or pass --db PATH before the command.

## Try it without API calls

    python bench.py resolve experiments/modular-pilot.yaml
    python bench.py plan experiments/modular-pilot.yaml
    python bench.py matrix modular-pilot
    python bench.py scores modular-pilot --evaluator evaluators/judge.yaml
    python bench.py generate modular-pilot
    python bench.py evaluate modular-pilot --evaluator evaluators/judge.yaml

Resolve prints the expanded manifest after a trial import in memory. It does not open your project database, check frozen plan names against that database, or verify provider availability. Plan saves a snapshot. Generate and evaluate above are previews. No paid calls occur without --execute.

The modular pilot uses the exact input and config contents of examples/openrouter.yaml, with a different plan name. An existing pilot in the same DB and shared pool should reuse all samples and matching grades, including the original exhausted sample. Spending is accounted for on the original dispatching plan. Reused data is not independent evidence.

## Authoring

- Keep experiment manifests directly in experiments/. The project root is the parent of that directory. For a manifest elsewhere its own folder is the root. References are relative to the file containing them, not the working directory. Use trusted definitions within the root.
- scenario_files and config_files accept lists of relative .yaml/.yml paths, directories (recursive), or glob patterns. For example, use '../scenarios/knowledge/*.yaml' or '../scenarios/**/*.yaml'. The folder is for selection. The rubric determines each scoring category. Matching is sorted per selector, duplicate paths are deduplicated and unmatched selectors are errors.
- Each file contains one definition. The filename stem is the default ID. An optional top-level id overrides it. IDs must be unique within their section. Inline scenarios and configs can coexist with external ones. Keep using pairs to restrict combinations.
- Scenario files contain input and rubric. The input may use character_file, persona_file, lore_file, memory_file, state_file and user_file for text. Select either the literal field or the corresponding file. Text is read as UTF-8 with normalized line endings and exactly one final newline removed if present. No template interpolation.
- Config files use normal inference fields with system or system_file. For a model × prompt experiment use configurations without either field, and set prompt_files in the experiment. See experiments/prompt-comparison.yaml. A config named kimi crossed with baseline.txt becomes kimi__baseline, which you can use in pairs. Identical effective combinations within a single plan are rejected to prevent double counting.
- Example for adding a factor: copy configurations/models/kimi.yaml to a differently named model file, change the settings, then change config_files in a newly named experiment to ['../configurations/models/*.yaml']. Preview the expanded combinations before executing.
- Every run after import uses snapshots, even if source files change or disappear. Change name to import edits or expanded globs. Use manifest NAME to inspect the saved contents. Matching effective inputs and settings reuse prior samples. A rubric change only requires fresh grading. Set a distinct pool for fresh independent samples.
- Run python -m unittest -q against the original examples. Keep custom definitions outside the supplied example folders if running fixture tests.

# RPBench 0.4 — OpenRouter evaluation

Python 3.10+ on Linux. Upgrade from 0.3 by stopping all workers and copying bench.py, runner.py, judge.py, judge.sql and evaluators/judge.yaml into the same project. Keep the other source and SQL files, .env, custom plans and bench.sqlite. Merge any local changes first. Include test_judge.py to run the new tests. First connection creates a .v2-*.bak beside the database before upgrading schema version 2 to 3. Never commit databases, .bak or .env files.

## Review and execute

    python bench.py evaluate openrouter-pilot --evaluator evaluators/judge.yaml
    python bench.py evaluate openrouter-pilot --evaluator evaluators/judge.yaml --show-request --limit 1
    python bench.py evaluate openrouter-pilot --evaluator evaluators/judge.yaml --execute --limit 1 --budget 0.10 --reserve 0.02
    python bench.py scores openrouter-pilot --evaluator evaluators/judge.yaml --details
    python bench.py evaluate openrouter-pilot --evaluator evaluators/judge.yaml --execute --concurrency 2 --budget 0.10 --reserve 0.02

Only --execute sends requests. Requires OPENROUTER_API_KEY. The example judge is a starting point, not calibrated. Change its model and settings to select an endpoint supporting strict JSON schema. The judge receives the scenario input, system instructions, visible answer and rubric. Metadata and reasoning from the tested model are excluded. Content you authored can itself reveal identities. Preview before sharing private material. Never embed credentials.

The evaluator file's complete contents identify a judge revision after canonical serialization. Copy the file before editing to keep querying old scores. Change id if you change the grading protocol in code. Grades match by result, rubric snapshot and evaluator snapshot across plans. Only complete results are eligible. Missing, truncated, exhausted, empty, structured refusal and malformed outputs are excluded. Review stats separately. Use --regrade to include already graded samples. --limit always starts from the first eligible sample, so use a new evaluator id for a resumable second pass. History retains every grade and raw judge reply. Scores uses the most recent valid grade per result for the specified rubric and evaluator. Rates count assertions and exclude inconclusive or ungraded marks. A dash means no decisive assertions. Read --details to check evidence against the actual responses.

Grading spend is separate from generation, cumulative per plan across judges. --reserve is an estimate per request. Concurrent requests and actual costs above that estimate can overshoot --budget. Unpriced requests retain reservations. Use provider-side credit limits. A failed, uncertain, over-reserve or unpriced call stops new work and exits 2 after draining other calls. Inspect history SAMPLE. With workers stopped, use python bench.py recover-grades to classify stranded grading jobs as unknown. Append --retry SAMPLE to evaluate to select exactly one failed/unknown/invalid evaluation. Retrying may charge twice. Old valid grades still count if regrading fails.

Tests use local fixtures and a loopback HTTP server. No live API check is included.

# RPBench 0.3 — generation diagnostics

Upgrade from 0.2 by copying bench.py and reports.py into your project. Keep the existing database, runner and SQL files. Optional test_reports.py contains regression tests. Merge any local changes to bench.py. If installed, python-dotenv loads .env beside bench.py without replacing exported variables. No new required packages. No schema change from 0.2.

    python bench.py inspect 9
    python bench.py stats openrouter-pilot

These commands read a snapshot of the local ledger. They never call OpenRouter or create grades. Inspect shows the first choice's visible response, with user text and metadata. History remains the raw audit view. The optional evaluator should use only complete responses by default. Manual grade still accepts all results.

Stats reports execution states, counts and means by configuration and across all results, and identifies exceptional samples. Missing metrics are excluded from each mean. Cost sums available prices of completed samples including reused samples. Use spend for the plan's actual dispatch accounting, including retries and reservations.

- Complete means visible text with no detected truncation, explicit refusal or error. This does not imply correctness.
- Trunc means visible text and a length stop.
- Exhaust means no visible text, a length stop and reported evidence of reasoning. This is a heuristic.
- Empty means no visible text and insufficient evidence for exhaustion.
- Refusal uses structured refusal or content_filter signals. A prose-only refusal can appear as complete.
- Bad means malformed saved result data. Unknown/error attempts remain execution states and never enter the results denominator.

The runner does not regenerate unusable samples automatically. Change the prompt or token budget in a newly named plan to compare against the original.

# RPBench 0.2 — OpenRouter generation

Python 3.10+ and PyYAML. Live execution uses a POSIX local file lock (Linux). Use a local disk. No new pip dependencies. See the 0.4 grading guide above.

## Upgrade from 0.1

Stop all older processes. Keep your database and custom plans. Copy bench.py, schema.sql, runner.py, worker.sql and examples/openrouter.yaml into the corresponding locations. Use the same working directory or --db path. The first connection to a v1 database makes an adjacent .bak and adds dispatch and receipt tables. Check with python bench.py check. Avoid opening v2 databases with older software. Do not commit database files, backups, prompts or API secrets to Git.

## New online workflow

Install as below first. The offline pilot remains unchanged. Edit the new example before planning if desired. Check model availability and pricing before executing. The example uses Kimi K3.2 Flash, two scenarios, two instruction variants and two repetitions.

    python bench.py plan examples/openrouter.yaml
    python bench.py generate openrouter-pilot --show-request --limit 1
    python bench.py status openrouter-pilot

Preview never sends. For a paid trial in Bash, enter your key at the hidden prompt. Only run this with data you want to send to OpenRouter and its provider.

    read -rsp 'OpenRouter API key: ' OPENROUTER_API_KEY; echo
    export OPENROUTER_API_KEY
    python bench.py generate openrouter-pilot --execute --limit 1 --budget 0.10 --reserve 0.02
    python bench.py spend openrouter-pilot
    python bench.py matrix openrouter-pilot

Inspect history using the sample number from status. Resume remaining missing samples with the same cumulative budget:

    python bench.py generate openrouter-pilot --execute --concurrency 2 --budget 0.10 --reserve 0.02
    unset OPENROUTER_API_KEY

Budget is a scheduling threshold in USD for dispatches charged to this plan. Repeating the command does not reset spending. Each new call needs room for --reserve, including concurrent calls. Choose a conservative upper estimate per call. Actual usage.cost replaces that estimate when available. Missing prices (including errors and interrupted calls) keep the reservation. Historical manual imports and shared results from other plans don't count. An expensive call or outstanding calls can overshoot. Use a provider-side credit limit for financial protection. Budget amounts above are examples. No automatic top-ups or automatic retries.

Only one scheduler per database. Stop on first unpriced, over-reserve, failed or uncertain reply, then drain in-flight calls. An early stop exits 2. Ctrl+C during the network wait drains outstanding calls. After abrupt termination run python bench.py recover with all workers stopped. This classifies all outstanding dispatches as unknown. Inspect history and account activity first. --retry-errors includes technical errors alongside missing samples. --retry-unknown SAMPLE targets just one uncertain call and may double bill. Each retry retains previous attempts. A valid assistant message, including empty or length-limited output, closes its sample. Malformed replies, network exceptions and 5xx are unknown. Most 4xx responses are errors.

## Request format

Each config needs model, system and positive max_tokens. Optional provider (single slug), quantization (single value), temperature, reasoning (mapping), top_p, top_k, min_p, frequency_penalty, presence_penalty, repetition_penalty, seed and max_price (OpenRouter routing mapping). Provider fallback disabled, require_parameters enabled. Omit provider for automatic selection. Record the actual returned provider from the raw response when analyzing comparisons. Fixed seed applies to every repetition. Unsupported combinations may be rejected.

The builder orders system instructions, character, persona, lore, memory and state in one system message. Optional history is a list of role/content pairs (user or assistant), followed by required user text. Rubrics stay local. Review --show-request. Requests are nonstreaming. History includes request JSON without authentication, receipt metadata, and raw response in attempts. Timeouts default to 120 seconds per socket operation. Automated tests use a loopback server and dummy key.

## Offline walkthrough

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

Use JSON-compatible YAML with unique string keys. Quote timestamps, dates and words such as yes or no. Only explicit file fields described above are expanded. Include the full effective prompts, resolved persona, model settings and builder version when relevant. Never put API keys or auth headers in the files. Data is stored locally in plaintext.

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

