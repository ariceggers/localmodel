# localmodel

a linux terminal coding harness for local models. launch it in a project directory to inspect files, edit code, and optionally run isolated bash jobs. use the managed ollama backend or connect an existing openai-compatible model server.

## requirements

| for | requirements |
| --- | --- |
| launcher | linux or a linux distribution inside wsl2, python 3.9+ on `PATH`, and a writable home directory. the launcher uses the python standard library. the install below uses git and internet access. |
| default ollama backend | a supported gpu and driver, disk space for the runtime and model, and local access to port 11434. partial gpu offload passes the readiness check. the launcher reuses an existing service or installation. on linux x86_64 and arm64 it can install ollama for the current user automatically. initial setup needs tar and either zstd or ubuntu/debian’s apt-helper. [ollama hardware support](https://docs.ollama.com/gpu) |
| existing compatible server | start the application's openai-compatible http server, make a chat model available, and select its api base in localmodel. configure hardware and context length in the server. |
| models | allow disk space for the selected weights and enough gpu/system memory for inference. the example 7b download is 4.68 gigabytes. the default ollama context is 8,192 tokens. use at least that context length with compatible servers. cached runtimes and models work offline. [example model sizes](https://huggingface.co/bartowski/Qwen2.5-Coder-7B-Instruct-GGUF) |
| optional shell and benchmarks | bash at `/bin/bash`, python at `/usr/bin/python3`, bubblewrap with `--disable-userns`, and permission to create linux namespaces. install the build tools your project needs. ripgrep is optional. |
| change review | git 2.31+ and a git working tree. model-based review also needs a working inference backend. |
| optional mcp tools | the shell dependencies above and an installed stdio server that can run inside the project sandbox. |

## install

on ubuntu 24.04, including ubuntu inside wsl2, run the following in the linux terminal. for nvidia on wsl2, install the gpu driver on windows first. on native linux, install the driver for your distribution. check nvidia visibility from linux with `nvidia-smi`. [wsl gpu setup](https://learn.microsoft.com/en-us/windows/ai/directml/gpu-cuda-in-wsl)

```bash
sudo apt update
sudo apt install python3 git ca-certificates
git clone https://github.com/ariceggers/localmodel.git
cd localmodel
./localmodel update
export PATH="$HOME/.local/bin:$PATH"
localmodel --version
```

if your login shell does not already include `~/.local/bin`, add the export to `~/.bashrc`.

## start in a project

open a terminal in the project you want to work on and run `localmodel`. a prompt opens immediately. enter a request to use the default model, or type commands at `you>`.

```text
/help
/model bartowski/Qwen2.5-Coder-7B-Instruct-GGUF:Q4_K_M
/overview
/trace
```

`/model id` downloads missing ollama weights, tests the model, and saves a successful selection. bare `/model` shows the current selection. on a fresh install the default is llama 3.1 8b instruct, `Q4_K_M`. ollama accepts hugging face gguf repos as `owner/repo[:quant]`, model page urls, and ollama library models as `ollama:name[:tag]`. [hugging face gguf support](https://huggingface.co/docs/hub/ollama)

| command at `you>` | effect |
| --- | --- |
| `/backend`, `/backend name_or_url` | show or select the inference backend. |
| `/models`, `/model id`, `/test` | list available models, select one, or rerun its readiness check. |
| `/sessions`, `/resume [id]` | list and restore project sessions. |
| `/diff`, `/review [focus]` | show local git changes or ask the model for a read-only review. |
| `/repair --check "command" file request` | run a bash check before editing and after each saved candidate. |
| `/repair file request` | repair an existing file and verify that its contents changed. quote paths containing spaces. |
| `/mcp`, `/mcp connect program [arg ...]`, `/mcp off` | inspect, connect, or disconnect a local tools server. |
| `/shell on`, `/shell off` | start isolated bash or stop its jobs and disable it. |
| `/bench [runs] [report]` | benchmark the selected model in disposable projects. |
| `/version`, `/update [version]` | print the launcher version or install a release. restart after updating. |
| `/help`, `/exit` | list commands or leave the launcher. |

the cli also accepts `-m/--model`, `--test-only`, `--shell`, `--sessions`, `--resume [id]`, and `--version` for scripts. `localmodel --help` lists the full syntax.

## inference backends

**ollama (default).** on first model use, localmodel checks for the server on `127.0.0.1:11434`. if necessary, it starts ollama from your `PATH` or installs the pinned official linux runtime under `${XDG_DATA_HOME:-~/.local/share}/localmodel/ollama/`. managed installation checks the archive's sha-256 and needs no sudo, service registration, or interactive installer. allow space for the compressed archive and extracted libraries. ollama continues to own the model cache, including any `OLLAMA_MODELS` setting on its server. the readiness check verifies a json reply and positive gpu memory allocation. [upstream runtime release](https://github.com/ollama/ollama/releases/tag/v0.40.18)

**existing model servers.** select a preset or enter the server’s api base. the launcher uses `GET /models` and `POST /chat/completions` under that base. models must accept chat messages and return the requested json. the harness requests json mode and falls back to prompt-only formatting when the server explicitly rejects it. three consecutive malformed replies stop a request. use `/trace` to inspect their excerpts. the server manages downloads, model loading, and gpu placement. verify gpu offload in that application. [lm studio](https://lmstudio.ai/docs/developer/openai-compat) · [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) · [vllm](https://docs.vllm.ai/en/stable/serving/openai_compatible_server/)

| command | api base |
| --- | --- |
| `/backend lmstudio` | `http://127.0.0.1:1234/v1` |
| `/backend llamacpp` | `http://127.0.0.1:8080/v1` |
| `/backend vllm` | `http://127.0.0.1:8000/v1` |
| `/backend http://localhost:9000/v1` | custom server base |
| `/backend ollama` | native ollama api |

after switching, type `/models` and copy the exact server model id into `/model id`. with a single advertised model, an ordinary request selects it automatically. set `LOCALMODEL_API_KEY` in your terminal if your compatible server requires a bearer token. the selected endpoint receives the conversation, file excerpts, and tool results. a resumed session restores its recorded backend and model.

## storage

| data | default location |
| --- | --- |
| launcher | `~/.local/bin/localmodel` |
| selected model and backend | `${XDG_CONFIG_HOME:-~/.config}/localmodel/` |
| managed ollama runtime | `${XDG_DATA_HOME:-~/.local/share}/localmodel/ollama/` |
| model weights | the active server's model cache. a user-started ollama defaults to `~/.ollama/models/`. an existing service uses its own account and `OLLAMA_MODELS` setting. |
| sessions and managed server log | `${XDG_STATE_HOME:-~/.local/state}/localmodel/sessions/` and `ollama.log` under the same `localmodel/` directory |
| project changes | the directory where you ran `localmodel`. starting in a second project reuses the model cache and opens that project's session list. |

## update or reinstall

run these from any project directory.

```bash
localmodel --version         # show the installed version.
localmodel update            # install the latest stable release.
localmodel update v0.1.0     # install this exact release, including a downgrade.
```

for an older launcher that does not recognize `update`, run `git pull --ff-only && ./localmodel update` from the original git checkout. for an offline install from that checkout, run `install -Dm755 ./localmodel "$HOME/.local/bin/localmodel"`.

the updater checks the release asset's sha-256 and atomically replaces `~/.local/bin/localmodel`. when the contents change, it saves the previous copy as `~/.local/bin/localmodel.bak`, including any prompt edits. compare the two with `diff -u ~/.local/bin/localmodel.bak ~/.local/bin/localmodel`. models, configuration, and sessions live separately. restart the launcher to use the installed version. [releases](https://github.com/ariceggers/localmodel/releases) · [changelog](./CHANGELOG.md)

## benchmark models

`localmodel bench` runs three tasks in disposable projects with isolated bash. it requires the same bubblewrap setup as `--shell`. by default it uses the saved model and runs each task three times. repeat `-m` to compare models and use `--output` to save a json report. benchmark selections do not change your chat default.

```bash
localmodel bench --runs 1 --output bench.json
localmodel bench -m bartowski/Qwen2.5-Coder-7B-Instruct-abliterated-GGUF:Q4_K_M \
  -m bartowski/Qwen2.5-Coder-14B-Instruct-abliterated-GGUF:Q4_K_M --output comparison.json
```

the first two tasks trace a cli call and diagnose an invalid configuration. their graders check a requested final line against the fixture and verify the original files. to pass the repair task, the submitted implementation must pass the original unit test and the held-out cases in separate clean sandboxes. reports with `grader_version: 2` apply both checks. each model gets the same fixture for a given repetition, a fresh conversation per task, and temperature zero. ollama uses an 8,192-token context. set the matching context length yourself on compatible servers.

the report records pass rate, time per attempt, tool calls, failed command output tails, and token counts when the selected server supplies them. timing excludes model preparation and grading. results are checkpointed after each trial. a model setup or service error marks the comparison incomplete and exits nonzero. a completed benchmark can have failing tasks.

on multi-gpu hosts, ollama chooses model placement. the report lists the nvidia devices visible to `nvidia-smi` and separately records the model's aggregate `size_vram` in bytes from ollama. a listed card may be idle. the benchmark also works when the nvidia inventory is unavailable. [ollama multi-gpu scheduling](https://docs.ollama.com/faq#how-does-ollama-load-models-on-multiple-gpus)

### compare localmodel and aider on one gpu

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

results go under `${XDG_STATE_HOME:-~/.local/state}/localmodel/comparisons/` in a timestamped directory. override it with `--output new_directory`. `report.json` records model digest, hardware, versions, commits, wall time, process status, and patch scores after each trial. each tool has its own log, proposed patch when available, and test output. timing includes client startup and excludes model preparation and grading. compare both scores and logs. a single run is ten attempts on five issues. results stay on your machine.

#### measure whether a failing example helps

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

to measure the checked repair on fresh drafts, use the same paired command with `--check-feedback`. only the feedback arm can rerun the public example while editing. the control gets the same draft. both are graded against the same private tests. the report records which mode was used.

```bash
python3 benchmarks/compare_aider.py --check-feedback --feedback-pairs 3 --model qwen2.5-coder:7b
```

## working in a project

the assistant can list, search, read, write, edit, rename, and delete files under the launch directory. file tools operate as the calling user and do not follow symlinks.

an edit replaces one exact occurrence of the supplied text. a missing or ambiguous match returns a short excerpt from the current file and a suggested read offset. after two mismatches on the same file, the model must read it again before editing or overwriting it. if it ignores that instruction twice, localmodel stops the request and records the reason in `/trace`.

to verify a repair with a project test, quote the command and any path containing spaces.

```text
/repair --check "python3 -m unittest discover -s tests" parser.py handle an empty input file
```

the check runs in a bubblewrap shell in the workspace, including when interactive shell tools are off. each check gets 60 seconds. localmodel tries up to three proposals and reports success when the target has changed and the supplied check exits zero. for python files, the model can work on named functions separately. the editor checks each proposed function and supplies the outer indentation for method edits. after saving a patch, a retry keeps accepted edits in other functions when the failing check identifies the affected code. rejected proposals remain eligible for retry. if the check gives no location, the harness can revisit every selected function. if the file changes in another terminal before verification, the harness reports the conflict in `/trace` and leaves the repair unverified. inspect `/trace` for check results and rejected edits. a failing repair leaves the last saved edit available for inspection with `/diff`.

for a `/repair` target up to 8 kibibytes, localmodel includes a numbered copy when it fits the available prompt budget. the repair-specific system instruction lets the model finish by submitting several line replacements together. localmodel verifies the source still matches, checks every range, and saves the changes in one write. larger files use the paged file tools.

with `/repair`, a mismatch on the named file also shows nearby numbered lines. the model can replace one of those lines, including with a multiline change, while the file still matches the preview. five mismatches at the same location in the same file contents stop the repair, even across rereads. for a `.py` target, localmodel checks python syntax before saving. identical replacements leave the file untouched. three identical unchanged attempts stop the request. after three identical python syntax failures on an exact edit, the model gets one scoped retry against the current source when it fits. the result is recorded in `/trace`.

- `/overview` reads excerpts from up to six project files before requesting an explanation. the terminal shows which files it opened.
- `/prompt` prints the system message for the current chat, including the active tool instructions and any resume reminder.
- `/trace` shows what happened during the last model request. it lists tool calls in order, file reads, search hits, shell exit codes, and any compaction or shortened messages. token counts and generation time sum the values the inference server reports across the request, including summarization. the launcher saves the trace when the request ends. use `/trace` after `--resume` to see it again. both inspection commands run locally and stay out of the model's conversation.
- `/compact` summarizes earlier messages and keeps recent messages in context. compaction also runs automatically during long tasks.
- `/reset` clears the active context. the local transcript retains earlier turns. `/exit` ends the session.

to try search in a checkout of this repo, enter these two lines at `you>`.

```text
search for the literal "def run_turn(" and tell me which file and line define it.
/trace
```

the model can search without `--shell`. it supplies a case-sensitive literal and an optional directory, which defaults to the project root. each match includes a workspace-relative path, a 1-based line number, and a text excerpt. search skips hidden entries, common dependency and build directories, binary files, and files over 1 mebibyte. each call returns up to 25 matching lines and reports when it reaches a scan or result limit. a narrower query or directory can help.

## inspect and review changes

type `/diff` to see staged patches, unstaged patches, and untracked file excerpts under the launch directory. it runs offline, including before the first commit, and shows changes from every author. each tracked patch section is capped at 24 kibibytes. untracked output covers up to 24 paths with 2 kibibytes per text file. the launcher uses git's stored blobs and built-in conversions. projects using custom clean filters or text conversion programs can see different output from their usual git client.

type `/review` or `/review error handling` to send the changes to the selected model. it receives up to 6,000 bytes of patch context and can list, read, or search for more evidence. if the model repeats an inspection or asks for a ninth one, the harness uses the collected evidence for a final response. file edits, bash, and mcp calls are disabled for the review turn. use `/trace` afterward to inspect what the model checked. a clean working tree needs no inference.

## project instructions

put a regular `AGENTS.md` file in the directory where you launch the harness. for example, it can say “run `python3 -m unittest discover -s tests` before reporting an edit complete.” the launcher rereads up to 3 kibibytes for each chat turn, including resumed sessions. it looks only in the launch directory and skips symlinks. type `/prompt` to inspect the active instructions. edit `AGENTS.md` to update project conventions without reinstalling the launcher.

## connect a local mcp server

enable the shell sandbox and start a server by giving its program and arguments. from a checkout of this repository, try the included python symbol lookup server.

```text
/shell on
/mcp connect /usr/bin/python3 examples/python_symbols.py
/mcp
use the python_symbols tool on examples/python_symbols.py and report its functions and line numbers.
/trace
/mcp off
```

the server runs inside the same bubblewrap profile as a shell job. it can edit the project and gets private temporary storage and an isolated network. install its dependencies before connecting. each session supports one mcp tool server over stdio, discovers its tool schemas, and sends text or structured results to the selected model. closing the launcher, switching sessions, or disabling the shell disconnects it. start it again when you resume. [mcp stdio transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

## inspect and edit the system prompt

for an ordinary chat turn, the launcher sends your input as a user message. its instructions go in a separate system message before the conversation history. when the model calls a tool, the launcher sends the result back in a follow-up message. the chat instructions live in two strings in the [launcher source](./localmodel).

- `SYSTEM` tells the model how to inspect files, request tools with json, and return a final answer.
- `SHELL_INSTRUCTIONS` adds the bash, poll, and stop actions when you enable bash with `/shell on` or `--shell`. in file-only mode the launcher tells the model it has no shell tool.

at `you>`, enter `/prompt` to see the system message for the next ordinary request, including project guidance and connected mcp tools. to inspect both source strings from your terminal, run this command.

```bash
sed -n -e '/^SYSTEM = """/,/"""$/p' -e '/^SHELL_INSTRUCTIONS = """/,/"""$/p' "$(command -v localmodel)"
```

to edit the installed prompt, open nano directly at the base instructions.

```bash
nano '+/SYSTEM = """' "$(command -v localmodel)"
```

edit the prose inside the triple quotes. the shell instructions are directly below. keep the json action names, fields, and `{"answer":"..."}` format so the launcher can process replies. save with **ctrl+o**, **enter**, then exit with **ctrl+x**. restart `localmodel` in your project to load the edit. the launcher enforces workspace access and the shell setting in python.

reinstalling overwrites the installed copy. to keep an edit in your checkout, run these commands from the cloned repository.

```bash
nano '+/SYSTEM = """' ./localmodel
install -Dm755 localmodel "$HOME/.local/bin/localmodel"
```

other model inputs depend on the command. `/overview` and `/review` use a read-only system message. they supply project excerpts and git changes respectively. compaction uses a separate summarization prompt in `Conversation.context`. the startup check in `prepare` sends its own request for `{"answer":"ready"}` before chat begins.

## resume a session

run these commands in the same project directory. bare `localmodel` opens the prompt. a new transcript starts with the first request that needs it. use `/resume` to reopen a saved session before chatting.

```bash
localmodel --sessions
localmodel --resume
localmodel --resume --shell
```

resume selects the saved backend and model by default. pass `-m owner/repo:quant` to switch models while keeping the conversation. the launcher waits for a new request. shell jobs end with the old process, and recorded commands are never replayed.

each interactive session appends model-visible messages, tool calls, tool results, and summaries to a private jsonl file under `${XDG_STATE_HOME:-~/.local/state}/localmodel/sessions/`. files are grouped by the project's absolute path. they contain plaintext project excerpts and command output. one terminal can write a given session at a time. after a process is killed, resume and enter `/trace` to see the last recorded operations. an unfinished request shows `completion unconfirmed`. resuming does not replay its commands.

before each chat step, including after a tool result, the launcher estimates prompt size from utf-8 bytes and reserves space for a reply. when history exceeds the remaining budget, it reports compaction and asks the local model to summarize older messages. the chat continues with those notes, recent messages, and the active request. long individual messages can be excerpted for inference. the full transcript stays on disk. summaries can miss details.

## bash jobs

on ubuntu, install bubblewrap with `sudo apt install bubblewrap`. add `ripgrep` if you want the `rg` shell command. on systems with codex installed, the launcher can also use its bundled bubblewrap executable. run the isolation and model checks before opening shell chat.

```bash
localmodel --shell --test-only
localmodel --shell
```

ask the model to run the project's tests, fix a failure, and rerun the check. to run a command yourself, enter it at the `you>` prompt.

```text
/run git status --short
/run rg -n 'def prepare' .
/run python3 -m unittest discover -s tests -v
```

each job starts in `/workspace`, a writable mount of the launch directory. system tools under `/usr` are read-only. each job gets its own temporary home, temporary directory, and network namespace. preinstall project dependencies before starting an offline build. use a project checkout as the launch directory.

commands return combined stdout and stderr, a job id, and an exit code on completion. `/jobs` lists jobs, `/logs id` follows new output, and `/stop id` terminates a job. ctrl+c while following logs returns to the prompt. ending the session stops its jobs. the launcher keeps the latest 6,000 bytes of unread output per job and reports discarded bytes.

## test the launcher

```bash
python3 -m unittest discover -s tests -v
```

the tests cover file tools, model selection, bash jobs, session recovery, compaction, and grading. ci exercises the compatible http api with scripted replies and runs real bubblewrap isolation. pull requests and releases start a fresh managed ollama installation and check model discovery through both apis. on pull requests, qwen2.5-coder 1.5b also reviews a small python change on cpu. use `localmodel bench` for measurements on actual model weights. set `LOCALMODEL_REQUIRE_SANDBOX_TEST=1` when running the tests locally to require the live isolation check.

to check real model operations through a compatible server, pass a model id that the server already lists. the test creates a temporary project, repairs a file through the terminal client, runs a shell check, and resumes the session. it verifies the saved file's permissions and line endings.

```bash
python3 tests/live_checked_repair.py qwen2.5-coder:7b --base http://127.0.0.1:11434/v1
```

## cut a release

keep changes in the [unreleased section](./CHANGELOG.md#unreleased) of the changelog. for a release, set `VERSION` in `localmodel` and move the notes under a matching `## vx.y.z` heading. use a patch bump for fixes and a minor bump for features. during 0.x development, call out breaking changes in a minor release. merge the changes into `main` and wait for ci to pass.

from the updated `main` checkout, tag the tested commit and push the tag. ci checks the tag against the launcher version, reruns the suite, and publishes the executable with the changelog entry as its release notes.

```bash
tag="v$(./localmodel --version | cut -d' ' -f2)"
git tag -a "$tag" -m "localmodel $tag"
git push origin "refs/tags/$tag"
```

## license

localmodel is distributed under the [mit license](./LICENSE).
