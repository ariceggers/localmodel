# localmodel

A Linux terminal coding harness for local models. Launch it in a project directory to inspect files, edit code, and optionally run isolated Bash jobs. Use the managed Ollama backend or connect an existing OpenAI-compatible model server.

## Requirements

| For | Requirements |
| --- | --- |
| Launcher | Linux or a Linux distribution inside WSL2, Python 3.9+ on `PATH`, and a writable home directory. The launcher uses the Python standard library. The install below uses Git and internet access. |
| Default Ollama backend | A supported GPU and driver, disk space for the runtime and model, and local access to port 11434. Partial GPU offload passes the readiness check. The launcher reuses an existing service or installation. On Linux x86_64 and arm64 it can install Ollama for the current user automatically. Initial setup needs tar and either zstd or Ubuntu/Debian’s apt-helper. [Ollama hardware support](https://docs.ollama.com/gpu) |
| Existing compatible server | Start the application's OpenAI-compatible HTTP server, make a chat model available, and select its API base in localmodel. Configure hardware and context length in the server. |
| Models | Allow disk space for the selected weights and enough GPU/system memory for inference. The example 7B download is 4.68 GB. The default Ollama context is 8,192 tokens. Use at least that context length with compatible servers. Cached runtimes and models work offline. [Example model sizes](https://huggingface.co/bartowski/Qwen2.5-Coder-7B-Instruct-GGUF) |
| Optional shell and benchmarks | Bash at `/bin/bash`, Python at `/usr/bin/python3`, Bubblewrap with `--disable-userns`, and permission to create Linux namespaces. Install the build tools your project needs. Ripgrep is optional. |
| Change review | Git 2.31+ and a Git working tree. Model-based review also needs a working inference backend. |
| Optional MCP tools | The shell dependencies above and an installed stdio server that can run inside the project sandbox. |

## Install

On Ubuntu 24.04, including Ubuntu inside WSL2, run the following in the Linux terminal. For NVIDIA on WSL2, install the GPU driver on Windows first. On native Linux, install the driver for your distribution. Check NVIDIA visibility from Linux with `nvidia-smi`. [WSL GPU setup](https://learn.microsoft.com/en-us/windows/ai/directml/gpu-cuda-in-wsl)

```bash
sudo apt update
sudo apt install python3 git ca-certificates
git clone https://github.com/ariceggers/localmodel.git
cd localmodel
./localmodel update
export PATH="$HOME/.local/bin:$PATH"
localmodel --version
```

If your login shell does not already include `~/.local/bin`, add the export to `~/.bashrc`.

## Start in a project

Open a terminal in the project you want to work on and run `localmodel`. A prompt opens immediately. Enter a request to use the default model, or type commands at `you>`.

```text
/help
/model bartowski/Qwen2.5-Coder-7B-Instruct-GGUF:Q4_K_M
/overview
/trace
```

`/model ID` downloads missing Ollama weights, tests the model, and saves a successful selection. Bare `/model` shows the current selection. On a fresh install the default is Llama 3.1 8B Instruct, Q4_K_M. Ollama accepts Hugging Face GGUF repos as `OWNER/REPO[:QUANT]`, model page URLs, and Ollama library models as `ollama:NAME[:TAG]`. [Hugging Face GGUF support](https://huggingface.co/docs/hub/ollama)

| Command at `you>` | Effect |
| --- | --- |
| `/backend`, `/backend NAME_OR_URL` | Show or select the inference backend. |
| `/models`, `/model ID`, `/test` | List available models, select one, or rerun its readiness check. |
| `/sessions`, `/resume [ID]` | List and restore project sessions. |
| `/diff`, `/review [FOCUS]` | Show local Git changes or ask the model for a read-only review. |
| `/mcp`, `/mcp connect PROGRAM [ARG ...]`, `/mcp off` | Inspect, connect, or disconnect a local tools server. |
| `/shell on`, `/shell off` | Start isolated Bash or stop its jobs and disable it. |
| `/bench [RUNS] [REPORT]` | Benchmark the selected model in disposable projects. |
| `/version`, `/update [VERSION]` | Print the launcher version or install a release. Restart after updating. |
| `/help`, `/exit` | List commands or leave the launcher. |

The CLI also accepts `-m/--model`, `--test-only`, `--shell`, `--sessions`, `--resume [ID]`, and `--version` for scripts. `localmodel --help` lists the full syntax.

## Inference backends

**Ollama (default).** On first model use, localmodel checks for the server on `127.0.0.1:11434`. If necessary, it starts Ollama from your PATH or installs the pinned official Linux runtime under `${XDG_DATA_HOME:-~/.local/share}/localmodel/ollama/`. Managed installation checks the archive's SHA-256 and needs no sudo, service registration, or interactive installer. Allow space for the compressed archive and extracted libraries. Ollama continues to own the model cache, including any `OLLAMA_MODELS` setting on its server. The readiness check verifies a JSON reply and positive GPU memory allocation. [Upstream runtime release](https://github.com/ollama/ollama/releases/tag/v0.40.18)

**Existing model servers.** Select a preset or enter the server’s API base. The launcher uses `GET /models` and `POST /chat/completions` under that base. Models must accept chat messages and return the requested JSON. The harness requests JSON mode and falls back to prompt-only formatting when the server explicitly rejects it. Three consecutive malformed replies stop a request. Use `/trace` to inspect their excerpts. The server manages downloads, model loading, and GPU placement. Verify GPU offload in that application. [LM Studio](https://lmstudio.ai/docs/developer/openai-compat) · [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) · [vLLM](https://docs.vllm.ai/en/stable/serving/openai_compatible_server/)

| Command | API base |
| --- | --- |
| `/backend lmstudio` | `http://127.0.0.1:1234/v1` |
| `/backend llamacpp` | `http://127.0.0.1:8080/v1` |
| `/backend vllm` | `http://127.0.0.1:8000/v1` |
| `/backend http://localhost:9000/v1` | Custom server base |
| `/backend ollama` | Native Ollama API |

After switching, type `/models` and copy the exact server model ID into `/model ID`. With a single advertised model, an ordinary request selects it automatically. Set `LOCALMODEL_API_KEY` in your terminal if your compatible server requires a bearer token. The selected endpoint receives the conversation, file excerpts, and tool results. A resumed session restores its recorded backend and model.

## Storage

| Data | Default location |
| --- | --- |
| Launcher | `~/.local/bin/localmodel` |
| Selected model and backend | `${XDG_CONFIG_HOME:-~/.config}/localmodel/` |
| Managed Ollama runtime | `${XDG_DATA_HOME:-~/.local/share}/localmodel/ollama/` |
| Model weights | The active server's model cache. A user-started Ollama defaults to `~/.ollama/models/`. An existing service uses its own account and `OLLAMA_MODELS` setting. |
| Sessions and managed server log | `${XDG_STATE_HOME:-~/.local/state}/localmodel/sessions/` and `ollama.log` under the same `localmodel/` directory |
| Project changes | The directory where you ran `localmodel`. Starting in a second project reuses the model cache and opens that project's session list. |

## Update or reinstall

Run these from any project directory.

```bash
localmodel --version         # Show the installed version.
localmodel update            # Install the latest stable release.
localmodel update v0.1.0     # Install this exact release, including a downgrade.
```

For an older launcher that does not recognize `update`, run `git pull --ff-only && ./localmodel update` from the original Git checkout. For an offline install from that checkout, run `install -Dm755 ./localmodel "$HOME/.local/bin/localmodel"`.

The updater checks the release asset's SHA-256 and atomically replaces `~/.local/bin/localmodel`. When the contents change, it saves the previous copy as `~/.local/bin/localmodel.bak`, including any prompt edits. Compare the two with `diff -u ~/.local/bin/localmodel.bak ~/.local/bin/localmodel`. Models, configuration, and sessions live separately. Restart the launcher to use the installed version. [Releases](https://github.com/ariceggers/localmodel/releases) · [Changelog](./CHANGELOG.md)

## Benchmark models

`localmodel bench` runs three tasks in disposable projects with isolated Bash. It requires the same Bubblewrap setup as `--shell`. By default it uses the saved model and runs each task three times. Repeat `-m` to compare models and use `--output` to save a JSON report. Benchmark selections do not change your chat default.

```bash
localmodel bench --runs 1 --output bench.json
localmodel bench -m bartowski/Qwen2.5-Coder-7B-Instruct-abliterated-GGUF:Q4_K_M \
  -m bartowski/Qwen2.5-Coder-14B-Instruct-abliterated-GGUF:Q4_K_M --output comparison.json
```

The first two tasks trace a CLI call and diagnose an invalid configuration. Their graders check a requested final line against the fixture and verify the original files. To pass the repair task, the submitted implementation must pass the original unit test and the held-out cases in separate clean sandboxes. Reports with `grader_version: 2` apply both checks. Each model gets the same fixture for a given repetition, a fresh conversation per task, and temperature zero. Ollama uses an 8,192-token context. Set the matching context length yourself on compatible servers.

The report records pass rate, time per attempt, tool calls, failed command output tails, and token counts when the selected server supplies them. Timing excludes model preparation and grading. Results are checkpointed after each trial. A model setup or service error marks the comparison incomplete and exits nonzero. A completed benchmark can have failing tasks.

On multi-GPU hosts, Ollama chooses model placement. The report lists the NVIDIA devices visible to `nvidia-smi` and separately records the model's aggregate `size_vram` in bytes from Ollama. A listed card may be idle. The benchmark also works when the NVIDIA inventory is unavailable. [Ollama multi-GPU scheduling](https://docs.ollama.com/faq#how-does-ollama-load-models-on-multiple-gpus)

### Compare localmodel and Aider on one GPU

From a **full Git clone** of this repository, run the following in your Linux terminal. The comparison uses the same Ollama model for both clients. On Ubuntu, install Git, Python venv, and Bubblewrap first.

```bash
sudo apt-get install -y git python3-venv bubblewrap
python3 -m venv "$HOME/.local/share/localmodel/aider-venv"
"$HOME/.local/share/localmodel/aider-venv/bin/python" -m pip install 'aider-chat==0.86.0'
python3 benchmarks/compare_aider.py --verify
python3 benchmarks/compare_aider.py --aider "$HOME/.local/share/localmodel/aider-venv/bin/aider"
```

The default model is `qwen2.5-coder:7b`. The runner starts or reuses local Ollama, downloads missing weights, checks GPU allocation, and runs ten unattended trials. Use `--model NAME:TAG` for another Ollama tag (including `hf.co/OWNER/REPO:QUANT`) or `--case search-lines` for two trials. Both clients request 8,192 context tokens, temperature zero, and up to 2,048 output tokens per response. Each gets five minutes per trial by default. Supply `--timeout SECONDS` to change it.

The five cases cover search line numbering, UTF-8 context budgets, the repair grader, Git ignore rules, and malformed model replies. To fit small context windows, both clients receive the same editable definitions extracted from the historical launcher and the same issue text. The localmodel trial uses its file-tool loop. Aider uses diff edits with automatic lint, tests, and shell suggestions disabled. Neither receives the regression tests. The grader reinserts edits in the starting launcher and runs two original tests in a fresh Bubblewrap sandbox. `--verify` checks that every baseline reproduces its defect and every reference edit passes. This measures focused repairs with file locations supplied.

To rerun a single localmodel trial after changing the harness, use the same model tag as the earlier report. This command only requires localmodel's benchmark dependencies.

```bash
python3 benchmarks/compare_aider.py --tool localmodel --case context-budget --model qwen2.5-coder:7b
```

Results go under `${XDG_STATE_HOME:-~/.local/state}/localmodel/comparisons/` in a timestamped directory. Override it with `--output NEW_DIRECTORY`. `report.json` records model digest, hardware, versions, commits, wall time, process status, and patch scores after each trial. Each tool has its own log, proposed patch when available, and test output. Timing includes client startup and excludes model preparation and grading. Compare both scores and logs. A single run is ten attempts on five issues. Results stay on your machine.

#### Measure whether a failing example helps

```bash
python3 benchmarks/compare_aider.py --feedback-pairs 3 --model qwen2.5-coder:7b
```

This runs nine localmodel sessions on the historical `context-budget` issue. For each pair, the model writes one draft. Two new sessions then revise identical copies with the same request and time limit. The feedback session also sees the Python check for `excerpt("café", 0) == ""` and its actual output on that draft. The control session receives only the revision request. The runner alternates which revision goes first. Use `--tool aider --aider /path/to/aider` to run the same experiment with Aider.

The runner reinserts each valid submission into the historical launcher and executes the public example inside a fresh Bubblewrap sandbox. It grades the patch separately with the two original private tests. `report.json` records the starting file hash, public result and private score for each attempt. `pair_outcomes` counts pairs where both revisions passed, only the control passed, only the feedback revision passed, or neither passed. `failed_example_drafts` shows how often each revision fixed an observed public failure and passed private grading. An interrupted client or an ungradable initial draft makes the pair incomplete. Each attempt directory keeps its submitted file and public output when available. Three pairs are a small sample on one issue.

## Working in a project

The assistant can list, search, read, write, edit, rename, and delete files under the launch directory. File tools operate as the calling user and do not follow symlinks.

An edit replaces one exact occurrence of the supplied text. A missing or ambiguous match returns a short excerpt from the current file and a suggested read offset. After two mismatches on the same file, the model must read it again before editing or overwriting it. If it ignores that instruction twice, localmodel stops the request and records the reason in `/trace`.

- `/overview` reads excerpts from up to six project files before requesting an explanation. The terminal shows which files it opened.
- `/prompt` prints the system message for the current chat, including the active tool instructions and any resume reminder.
- `/trace` shows what happened during the last model request. It lists tool calls in order, file reads, search hits, shell exit codes, and any compaction or shortened messages. Token counts and generation time sum the values the inference server reports across the request, including summarization. The launcher saves the trace when the request ends. Use `/trace` after `--resume` to see it again. Both inspection commands run locally and stay out of the model's conversation.
- `/compact` summarizes earlier messages and keeps recent messages in context. Compaction also runs automatically during long tasks.
- `/reset` clears the active context. The local transcript retains earlier turns. `/exit` ends the session.

To try search in a checkout of this repo, enter these two lines at `you>`.

```text
Search for the literal "def run_turn(" and tell me which file and line define it.
/trace
```

The model can search without `--shell`. It supplies a case-sensitive literal and an optional directory, which defaults to the project root. Each match includes a workspace-relative path, a 1-based line number, and a text excerpt. Search skips hidden entries, common dependency and build directories, binary files, and files over 1 MiB. Each call returns up to 25 matching lines and reports when it reaches a scan or result limit. A narrower query or directory can help.

## Inspect and review changes

Type `/diff` to see staged patches, unstaged patches, and untracked file excerpts under the launch directory. It runs offline, including before the first commit, and shows changes from every author. Each tracked patch section is capped at 24 KiB. Untracked output covers up to 24 paths with 2 KiB per text file. The launcher uses Git's stored blobs and built-in conversions. Projects using custom clean filters or text conversion programs can see different output from their usual Git client.

Type `/review` or `/review error handling` to send the changes to the selected model. It receives up to 6,000 bytes of patch context and can list, read, or search for more evidence. If the model repeats an inspection or asks for a ninth one, the harness uses the collected evidence for a final response. File edits, Bash, and MCP calls are disabled for the review turn. Use `/trace` afterward to inspect what the model checked. A clean working tree needs no inference.

## Project instructions

Put a regular `AGENTS.md` file in the directory where you launch the harness. For example, it can say “Run `python3 -m unittest discover -s tests` before reporting an edit complete.” The launcher rereads up to 3 KiB for each chat turn, including resumed sessions. It looks only in the launch directory and skips symlinks. Type `/prompt` to inspect the active instructions. Edit `AGENTS.md` to update project conventions without reinstalling the launcher.

## Connect a local MCP server

Enable the shell sandbox and start a server by giving its program and arguments. From a checkout of this repository, try the included Python symbol lookup server.

```text
/shell on
/mcp connect /usr/bin/python3 examples/python_symbols.py
/mcp
Use the python_symbols tool on examples/python_symbols.py and report its functions and line numbers.
/trace
/mcp off
```

The server runs inside the same Bubblewrap profile as a shell job. It can edit the project and gets private temporary storage and an isolated network. Install its dependencies before connecting. Each session supports one MCP tool server over stdio, discovers its tool schemas, and sends text or structured results to the selected model. Closing the launcher, switching sessions, or disabling the shell disconnects it. Start it again when you resume. [MCP stdio transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

## Inspect and edit the system prompt

For an ordinary chat turn, the launcher sends your input as a user message. Its instructions go in a separate system message before the conversation history. When the model calls a tool, the launcher sends the result back in a follow-up message. The chat instructions live in two strings in the [launcher source](./localmodel).

- `SYSTEM` tells the model how to inspect files, request tools with JSON, and return a final answer.
- `SHELL_INSTRUCTIONS` adds the Bash, poll, and stop actions when you enable Bash with `/shell on` or `--shell`. In file-only mode the launcher adds the sentence `You have no shell tool.`

At `you>`, enter `/prompt` to see the system message for the next ordinary request, including project guidance and connected MCP tools. To inspect both source strings from your terminal, run this command.

```bash
sed -n -e '/^SYSTEM = """/,/"""$/p' -e '/^SHELL_INSTRUCTIONS = """/,/"""$/p' "$(command -v localmodel)"
```

To edit the installed prompt, open Nano directly at the base instructions.

```bash
nano '+/SYSTEM = """' "$(command -v localmodel)"
```

Edit the prose inside the triple quotes. The shell instructions are directly below. Keep the JSON action names, fields, and `{"answer":"..."}` format so the launcher can process replies. Save with **Ctrl+O**, **Enter**, then exit with **Ctrl+X**. Restart `localmodel` in your project to load the edit. The launcher enforces workspace access and the shell setting in Python.

Reinstalling overwrites the installed copy. To keep an edit in your checkout, run these commands from the cloned repository.

```bash
nano '+/SYSTEM = """' ./localmodel
install -Dm755 localmodel "$HOME/.local/bin/localmodel"
```

Other model inputs depend on the command. `/overview` and `/review` use a read-only system message. They supply project excerpts and Git changes respectively. Compaction uses a separate summarization prompt in `Conversation.context`. The startup check in `prepare` sends its own request for `{"answer":"ready"}` before chat begins.

## Resume a session

Run these commands in the same project directory. Bare `localmodel` opens the prompt. A new transcript starts with the first request that needs it. Use `/resume` to reopen a saved session before chatting.

```bash
localmodel --sessions
localmodel --resume
localmodel --resume --shell
```

Resume selects the saved backend and model by default. Pass `-m OWNER/REPO:QUANT` to switch models while keeping the conversation. The launcher waits for a new request. Shell jobs end with the old process, and recorded commands are never replayed.

Each interactive session appends model-visible messages, tool calls, tool results, and summaries to a private JSONL file under `${XDG_STATE_HOME:-~/.local/state}/localmodel/sessions/`. Files are grouped by the project's absolute path. They contain plaintext project excerpts and command output. One terminal can write a given session at a time.

Before each chat step, including after a tool result, the launcher estimates prompt size from UTF-8 bytes and reserves space for a reply. When history exceeds the remaining budget, it prints `Compacting …` and asks the local model to summarize older messages. The chat continues with those notes, recent messages, and the active request. Long individual messages can be excerpted for inference. The full transcript stays on disk. Summaries can miss details.

## Bash jobs

On Ubuntu, install Bubblewrap with `sudo apt install bubblewrap`. Add `ripgrep` if you want the `rg` shell command. On systems with Codex installed, the launcher can also use its bundled Bubblewrap executable. Run the isolation and model checks before opening shell chat.

```bash
localmodel --shell --test-only
localmodel --shell
```

Ask the model to run the project's tests, fix a failure, and rerun the check. To run a command yourself, enter it at the `you>` prompt:

```text
/run git status --short
/run rg -n 'def prepare' .
/run python3 -m unittest discover -s tests -v
```

Each job starts in `/workspace`, a writable mount of the launch directory. System tools under `/usr` are read-only. Each job gets its own temporary home, temporary directory, and network namespace. Preinstall project dependencies before starting an offline build. Use a project checkout as the launch directory.

Commands return combined stdout and stderr, a job ID, and an exit code on completion. `/jobs` lists jobs, `/logs ID` follows new output, and `/stop ID` terminates a job. Ctrl+C while following logs returns to the prompt. Ending the session stops its jobs. The launcher keeps the latest 6,000 bytes of unread output per job and reports discarded bytes.

## Test the launcher

```bash
python3 -m unittest discover -s tests -v
```

The tests cover file tools, model selection, Bash jobs, session recovery, compaction, and grading. CI exercises the compatible HTTP API with scripted replies and runs real Bubblewrap isolation. Pull requests and releases start a fresh managed Ollama installation and check model discovery through both APIs. On pull requests, Qwen2.5-Coder 1.5B also reviews a small Python change on CPU. Use `localmodel bench` for measurements on actual model weights. Set `LOCALMODEL_REQUIRE_SANDBOX_TEST=1` when running the tests locally to require the live isolation check.

## Cut a release

Keep changes under `Unreleased` in the changelog. For a release, set `VERSION` in `localmodel` and move the notes under a matching `## vX.Y.Z` heading. Use a patch bump for fixes and a minor bump for features. During 0.x development, call out breaking changes in a minor release. Merge the changes into `main` and wait for CI to pass.

From the updated `main` checkout, tag the tested commit and push the tag. CI checks the tag against the launcher version, reruns the suite, and publishes the executable with the changelog entry as its release notes.

```bash
tag="v$(./localmodel --version | cut -d' ' -f2)"
git tag -a "$tag" -m "localmodel $tag"
git push origin "refs/tags/$tag"
```

## License

localmodel is distributed under the [MIT License](./LICENSE).
