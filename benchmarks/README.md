# benchmarking

`localmodel bench` runs three tasks in disposable projects with isolated bash. it requires the same bubblewrap setup as `--shell`. by default it uses the saved model and runs each task three times. repeat `-m` to compare models and use `--output` to save a json report. benchmark selections do not change your chat default.

```bash
localmodel bench --runs 1 --output bench.json
localmodel bench -m bartowski/Qwen2.5-Coder-7B-Instruct-abliterated-GGUF:Q4_K_M \
  -m bartowski/Qwen2.5-Coder-14B-Instruct-abliterated-GGUF:Q4_K_M --output comparison.json
```

the first two tasks trace a cli call and diagnose an invalid configuration. their graders check a requested final line against the fixture and verify the original files. to pass the repair task, the submitted implementation must pass the original unit test and the held-out cases in separate clean sandboxes. reports with `grader_version: 2` apply both checks. each model gets the same fixture for a given repetition, a fresh conversation per task, and temperature zero. ollama uses an 8,192-token context. set the matching context length yourself on compatible servers.

the report records pass rate, time per attempt, tool calls, failed command output tails, and token counts when the selected server supplies them. timing excludes model preparation and grading. results are checkpointed after each trial. a model setup or service error marks the comparison incomplete and exits nonzero. a completed benchmark can have failing tasks.

on multi-gpu hosts, ollama chooses model placement. the report lists the nvidia devices visible to `nvidia-smi` and separately records the model's aggregate `size_vram` in bytes from ollama. a listed card may be idle. the benchmark also works when the nvidia inventory is unavailable. [ollama multi-gpu scheduling](https://docs.ollama.com/faq#how-does-ollama-load-models-on-multiple-gpus)

## compare localmodel and aider on one gpu

run the following commands from the root of a **full git clone** of this repository. the comparison uses the same ollama model for both clients. on ubuntu, install git, python venv, and bubblewrap first.

```bash
sudo apt-get install -y git python3-venv bubblewrap
python3 -m venv "$HOME/.local/share/localmodel/aider-venv"
"$HOME/.local/share/localmodel/aider-venv/bin/python" -m pip install 'aider-chat==0.86.0'
python3 benchmarks/compare_aider.py --verify
python3 benchmarks/compare_aider.py --aider "$HOME/.local/share/localmodel/aider-venv/bin/aider"
```

the default model is `qwen2.5-coder:7b`. the runner starts or reuses local ollama, downloads missing weights, checks gpu allocation, and runs twelve unattended trials. use `--model name:tag` for another ollama tag (including `hf.co/owner/repo:quant`) or `--case search-lines` for two trials. both clients request 8,192 context tokens, temperature zero, and up to 2,048 output tokens per response. each gets five minutes per trial by default. supply `--timeout seconds` to change it.

the six cases cover search line numbering, utf-8 context budgets, the repair grader, git ignore rules, malformed model replies, and recovery after a file operation was interrupted. to fit small context windows, both clients receive the same editable definitions extracted from the historical launcher and the same issue text. the localmodel trial uses its file-tool loop. aider uses diff edits with automatic lint, tests, and shell suggestions disabled. neither receives the regression tests. the grader reinserts edits in the starting launcher and runs two original tests in a fresh bubblewrap sandbox. `--verify` checks that every baseline reproduces its defect and every reference edit passes. this measures focused repairs with file locations supplied.

to rerun a single localmodel trial after changing the harness, use the same model tag as the earlier report. this command only requires localmodel's benchmark dependencies.

```bash
python3 benchmarks/compare_aider.py --tool localmodel --case context-budget --model qwen2.5-coder:7b
```

results go under `${XDG_STATE_HOME:-~/.local/state}/localmodel/comparisons/` in a timestamped directory. override it with `--output new_directory`. `report.json` records model digest, hardware, versions, commits, wall time, process status, and patch scores after each trial. each tool has its own log, proposed patch when available, and test output. timing includes client startup and excludes model preparation and grading. compare both scores and logs. results stay on your machine.

## isolate one failed repair

each attempt saves the submitted `focus.py` if the file is readable, including after a timeout or syntax error. use `agent_status` and `changed` in `report.json` to see whether the process finished and whether it edited the file. `private_status` records `pass`, `fail`, `timeout`, or `ungraded`. a worker can time out and still leave a patch that can be graded. `agent-trace.json` records localmodel's tool calls and rejections. `tests.log` contains the private test failures when grading ran.

to reproduce a score, pass the saved file and the case name. this prints the file hash and runs the historical tests in bubblewrap. for `context-budget`, it also runs the public example separately. the command requires a full git clone and bubblewrap. it runs offline and exits nonzero for an invalid or failing submission.

```bash
python3 benchmarks/compare_aider.py --case context-budget --regrade /path/to/focus.py
```

## measure whether a failing example helps

```bash
python3 benchmarks/compare_aider.py --feedback-pairs 3 --model qwen2.5-coder:7b
```

the repair request follows the test output. when localmodel tries to finish with the target unchanged, it reads the file and gives the model one more opportunity to edit. a second unchanged answer is recorded as `unchanged`. each trial reports file changes separately from test scores.

the **real model feedback benchmark** workflow runs each pair on its own hosted cpu runner and uploads the report, patches, and logs. a manual run allows 30 minutes per attempt. pushing a commit to a branch under `bench/run-reviewed/` runs the same suite with the local five-minute limit. each new branch or update starts one run.

this runs nine localmodel sessions on the historical `context-budget` issue. for each pair, the model writes one draft. two new sessions then revise identical copies with the same request and time limit. the feedback session also sees the python check for `excerpt("café", 0) == ""` and its actual output on that draft. the control session receives only the revision request. the runner alternates which revision goes first. use `--tool aider --aider /path/to/aider` to run the same experiment with aider.

to test a retry on a patch the model already wrote, pass its saved `focus.py`. the runner copies the file, records its sha256, and grades it once. each pair uses two fresh sessions with that same starting file and the same time limit. only the feedback session receives the new public test output. private test results stay in the report and logs.

```bash
python3 benchmarks/compare_aider.py --feedback-pairs 1 --replay-draft /path/to/focus.py --model qwen2.5-coder:7b
python3 benchmarks/compare_aider.py --checked-repair /path/to/focus.py --model qwen2.5-coder:7b
```

the runner reinserts each valid submission into the historical launcher and executes the public example inside a fresh bubblewrap sandbox. it grades the patch separately with the two original private tests. `report.json` records the starting file hash, public result and private score for each attempt. `pair_outcomes` counts pairs where both revisions passed, only the control passed, only the feedback revision passed, or neither passed. `failed_example_drafts` shows how often each revision fixed an observed public failure and passed private grading. an interrupted client or an ungradable initial draft makes the pair incomplete. each attempt directory keeps its submitted file and public output when available. three pairs are a small sample on one issue.

`--checked-repair` succeeds when the public example fails on the starting file, passes on the saved edit, and private grading passes. if the example already passed, the report keeps the private score and the command exits with a diagnostic.

to measure the checked repair on fresh drafts, use the same paired command with `--check-feedback`. only the feedback arm can rerun the public example while editing. the control gets the same draft. both are graded against the same private tests. the report records which mode was used.

use `--case resume-operations` with either feedback mode to test recovery after an interrupted filesystem operation. its public example creates a directory and checks whether reopening the session reports it. private grading also covers moves, deletion, duplicate delivery, and incomplete operations.

```bash
python3 benchmarks/compare_aider.py --check-feedback --feedback-pairs 3 --model qwen2.5-coder:7b
```

## live workspace tests

use a model already loaded on a compatible server. the first command checks a repair, file permissions, line endings, and session resume. the second changes a file after the model reads it and checks both edits. add `--empty-after-save` to the second command to exercise recovery from an empty reply.

```bash
python3 tests/live_checked_repair.py qwen2.5-coder:7b --base http://127.0.0.1:11434/v1
python3 tests/live_stale_write.py qwen2.5-coder:7b
```

### interrupt and resume a dirty project

the last requested check must exit zero against the final versions of both edited files and the checker. the grader records the file versions outside the workspace when the check starts, matches the exit to that job, and reruns the check on a clean copy.

run these from the checkout with git, bubblewrap, and a model already loaded on a compatible server. the default endpoint is ollama on port 11434. each case creates a temporary git repository. the protocol and settings cases interrupt inference after the first edit. the rename case stops the process after the move reaches the journal. each case changes the second file while the launcher is closed, resumes in a new process, checks the index and user edits, and independently grades the saved files.

```bash
model='hf.co/mradermacher/Qwen2.5-Coder-7B-Instruct-OBLITERATED-GGUF:Q4_K_M'
for task in protocol settings rename; do
  python3 tests/live_resume_repair.py "$model" --case "$task" || exit 1
done
```
