# benchmarks

`localmodel bench` runs three tasks in disposable projects with isolated bash. it requires the same bubblewrap setup as `--shell`. by default it uses the saved model and runs each task three times. repeat `-m` to compare models and use `--output` to save a json report. benchmark selections do not change your chat default.

```bash
localmodel bench --runs 1 --output bench.json
localmodel bench -m bartowski/Qwen2.5-Coder-7B-Instruct-abliterated-GGUF:Q4_K_M \
  -m bartowski/Qwen2.5-Coder-14B-Instruct-abliterated-GGUF:Q4_K_M --output comparison.json
```

the first two tasks trace a cli call and diagnose an invalid configuration. grader version 3 checks the final answer and workspace. it rejects extra or missing entries, changed permissions or file types, and edits outside the permitted implementation. benchmark shells disable python bytecode writes by default. to pass the repair task, the submitted implementation must pass the original unit test and the held-out cases in separate clean sandboxes. grader versions 2 and 3 both run the visible and held-out packing checks. each model gets the same fixture for a given repetition, a fresh conversation per task, and temperature zero. ollama uses an 8,192-token context. set the matching context length yourself on compatible servers.

the report records the running launcher's sha-256, which also identifies the built-in grader. each trial records its starting fixture and task prompt hashes. trials that reach the agent include the initial system prompt hash.

to check a separate bash repair, run `python3 -B tests/live_shell_repair.py ollama:qwen2.5-coder:7b` from the repo. the model gets one failing check. the grader tests the saved script with additional arguments and checks neighboring files and permissions. use `--launcher /path/to/localmodel` to compare launchers that support this grader.

`passed` is true or false for a graded task. a trial error records `passed: null`, the error stage, available trace, usage, and tool count. later tasks still run. ctrl+c saves the interrupted attempt to the requested report and stops the suite. pass rate uses the number of graded tasks. the median covers timed agent attempts and excludes model preparation and grading. setup or trial errors make the command exit nonzero. results are checkpointed after each trial.

on multi-gpu hosts, ollama chooses model placement. the report lists the nvidia devices visible to `nvidia-smi` and separately records the model's aggregate `size_vram` in bytes from ollama. a listed card may be idle. the benchmark also works when the nvidia inventory is unavailable. [ollama multi-gpu scheduling](https://docs.ollama.com/faq#how-does-ollama-load-models-on-multiple-gpus)

## compare localmodel and aider on one gpu

from a **full git clone** of this repository, run the following in your linux terminal. the comparison uses the same ollama model for both clients. on ubuntu, install git, python venv, and bubblewrap first.

```bash
sudo apt-get install -y git python3-venv bubblewrap
python3 -m venv "$HOME/.local/share/localmodel/aider-venv"
"$HOME/.local/share/localmodel/aider-venv/bin/python" -m pip install 'aider-chat==0.86.0'
python3 benchmarks/compare_aider.py --verify
python3 benchmarks/compare_aider.py --aider "$HOME/.local/share/localmodel/aider-venv/bin/aider"
```

the default model is `qwen2.5-coder:7b`. the runner starts or reuses local ollama, downloads missing weights, checks gpu allocation, and runs ten unattended trials. use `--model name:tag` for another ollama tag (including `hf.co/owner/repo:quant`) or `--case search-lines` for two trials. both clients request 8,192 context tokens, temperature zero, and up to 2,048 output tokens per response. each gets five minutes per trial by default. supply `--timeout seconds` to change it.

the five cases cover search line numbering, utf-8 context budgets, the repair grader, git ignore rules, and malformed model replies. to fit small context windows, both clients receive the same editable definitions extracted from the historical launcher and the same issue text. the localmodel trial uses its file-tool loop. aider uses diff edits with automatic lint, tests, and shell suggestions disabled. neither receives the regression tests. the grader reinserts edits in the starting launcher and runs two original tests in a fresh bubblewrap sandbox. `--verify` checks that every baseline reproduces its defect and every reference edit passes. this measures focused repairs with file locations supplied.

to rerun a single localmodel trial after changing the harness, use the same model tag as the earlier report. this command only requires localmodel's benchmark dependencies.

```bash
python3 benchmarks/compare_aider.py --tool localmodel --case context-budget --model qwen2.5-coder:7b
```

results go under `${XDG_STATE_HOME:-~/.local/state}/localmodel/comparisons/` in a timestamped directory. override it with `--output new_directory`. `report.json` records model digest, hardware, versions, commits, launcher and runner hashes, and whether their tracked files were modified. each trial records its starting file, task prompt, and private test source hashes alongside timing and patch scores. each tool has its own log, proposed patch when available, and test output. timing includes client startup and excludes model preparation and grading. compare both scores and logs. a single run is ten attempts on five issues. results stay on your machine.

### measure whether a failing example helps

```bash
python3 benchmarks/compare_aider.py --feedback-pairs 3 --model qwen2.5-coder:7b
```

the repair request follows the test output. when localmodel tries to finish with the target unchanged, it reads the file and gives the model one more opportunity to edit. a second unchanged answer is recorded as `unchanged`. each trial reports file changes separately from test scores.

the same suite can run from the manual **real model feedback benchmark** workflow on github actions. each pair gets its own cpu runner and a 30-minute limit per attempt. the workflow preserves alternating revision order and uploads a report, patches, and logs for each pair. the local command uses a five-minute limit per attempt. use `--allow-cpu` and `--timeout 1800` to run with the hosted time limit locally.

this runs nine localmodel sessions on the historical `context-budget` issue. for each pair, the model writes one draft. two new sessions then revise identical copies with the same request and time limit. the feedback session also sees the python check for `excerpt("café", 0) == ""` and its actual output on that draft. the control session receives only the revision request. the runner alternates which revision goes first. use `--tool aider --aider /path/to/aider` to run the same experiment with aider.

the runner reinserts each valid submission into the historical launcher and executes the public example inside a fresh bubblewrap sandbox. it grades the patch separately with the two original private tests. `report.json` records the starting file hash, public result and private score for each attempt. `pair_outcomes` counts pairs where both revisions passed, only the control passed, only the feedback revision passed, or neither passed. `failed_example_drafts` shows how often each revision fixed an observed public failure and passed private grading. an interrupted client or an ungradable initial draft makes the pair incomplete. each attempt directory keeps its submitted file and public output when available. three pairs are a small sample on one issue.
