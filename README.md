# localmodel

A Linux coding-agent harness for local models. Ollama loads the model and runs inference. `localmodel` selects and tests a Hugging Face GGUF, gives the model tools for one project directory, and sends file contents, command output, and exit codes back to the model. The launcher uses the Python standard library.

## Requirements

**Install Ollama before your first chat.** Ollama downloads the model and runs inference. The launcher can start an installed Ollama server on `127.0.0.1:11434`. You can install and update the launcher, print its version, or list saved sessions before setting up Ollama.

| For | Requirements |
| --- | --- |
| Launcher | Linux or a Linux distribution inside WSL2, Python 3.9+ on `PATH`, and a writable home directory. The launcher uses only the Python standard library. |
| Installation below | Git to clone the repo, curl and zstd for Ollama's Linux installer, and internet access to download the software. |
| Chat, model tests, and benchmarks | The Linux `ollama` command on `PATH`, local access to port 11434, and a GPU with a driver supported by Ollama. The launcher checks for a positive GPU memory allocation. Partial GPU offload passes. CPU-only inference fails this check. [Ollama hardware support](https://docs.ollama.com/gpu) |
| Model storage and memory | Free disk space for the selected GGUF and enough combined GPU and system memory to load it with an 8,192-token context. The example 7B download is 4.68 GB. Runtime memory depends on the model and quantization. Internet access is needed for the first download of each model. Cached models can run offline. [Example model sizes](https://huggingface.co/bartowski/Qwen2.5-Coder-7B-Instruct-GGUF) |
| Optional `--shell` and `bench` | Bash at `/bin/bash`, Python at `/usr/bin/python3`, Bubblewrap (`bwrap` with `--disable-userns`), and permission to create Linux namespaces. Install the build tools your project needs to run. Ripgrep is optional. |

## Install

On Ubuntu 24.04, including Ubuntu inside WSL2, run the following in the Linux terminal. For NVIDIA on WSL2, install the compatible GPU driver on Windows first. On native Linux, install the driver for your distribution. NVIDIA users can check that the card is visible with `nvidia-smi` in the Linux terminal. [WSL GPU setup](https://learn.microsoft.com/en-us/windows/ai/directml/gpu-cuda-in-wsl) · [Ollama Linux setup](https://docs.ollama.com/linux)

```bash
sudo apt update
sudo apt install python3 git curl ca-certificates zstd
python3 --version
curl -fsSL https://ollama.com/install.sh | sh
ollama --version
```

Install the launcher as the user who will run it.

```bash
git clone https://github.com/ariceggers/localmodel.git
cd localmodel
./localmodel update
export PATH="$HOME/.local/bin:$PATH"
localmodel --version
```

If your login shell does not already include `~/.local/bin`, add the export to `~/.bashrc`.

## Download, test, run

Run these commands from the project directory the assistant should use.

```bash
# Download this quantization and test it without opening chat.
localmodel --model bartowski/Qwen2.5-Coder-7B-Instruct-GGUF:Q4_K_M --test-only

# Open chat with the last model that passed.
localmodel

# Switch models, test, and open chat in one command.
localmodel -m bartowski/Meta-Llama-3.1-8B-Instruct-GGUF:Q4_K_M
```

| Flag | Effect |
| --- | --- |
| `-m`, `--model OWNER/REPO[:QUANT]` | Select an Ollama-compatible Hugging Face GGUF repo. A model page URL also works. A successful check saves the selection. |
| `--test-only` | Run the startup checks and exit. Combine with `--shell` to check shell isolation as well. |
| `--shell` | Enable isolated Bash jobs in addition to the file tools. |
| `--resume [ID]` | Reopen the latest session for the current directory, or select a session by ID. |
| `--sessions` | List saved sessions in the current directory, newest first. Works offline. |
| `-h`, `--help` | Print usage. |

The first run defaults to Llama 3.1 8B Instruct, Q4_K_M. Choose a quantization listed on the model's **Files and versions** tab. The launcher pulls a missing model automatically. [Hugging Face GGUF support](https://huggingface.co/docs/hub/ollama)

A passing check means the model returned the expected JSON reply and Ollama reported a positive VRAM allocation for that model. Partial GPU offload passes. Use `ollama list` to see cached models and `ollama ps` to see which model is loaded and its CPU/GPU split.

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

The first two tasks trace a CLI call and diagnose an invalid configuration. Their graders check a requested final line against the fixture and verify the original files. To pass the repair task, the submitted implementation must pass the original unit test and the held-out cases in separate clean sandboxes. Reports with `grader_version: 2` apply both checks. Each model gets the same fixture for a given repetition, a fresh conversation per task, an 8,192-token context, and temperature zero.

The report records pass rate, time per attempt, tool calls, failed command output tails, and token counts when Ollama supplies them. Timing excludes model preparation and grading. Results are checkpointed after each trial. A model setup or service error marks the comparison incomplete and exits nonzero. A completed benchmark can have failing tasks.

On multi-GPU hosts, Ollama chooses model placement. The report lists the NVIDIA devices visible to `nvidia-smi` and separately records the model's aggregate `size_vram` in bytes from Ollama. A listed card may be idle. The benchmark also works when the NVIDIA inventory is unavailable. [Ollama multi-GPU scheduling](https://docs.ollama.com/faq#how-does-ollama-load-models-on-multiple-gpus)

## Working in a project

The assistant can list, search, read, write, edit, rename, and delete files under the launch directory. File tools operate as the calling user and do not follow symlinks.

- `/overview` reads excerpts from up to six project files before requesting an explanation. The terminal shows which files it opened.
- `/prompt` prints the system message for the current chat, including the active tool instructions and any resume reminder.
- `/trace` shows what happened during the last model request. It lists tool calls in order, file reads, search hits, shell exit codes, and any compaction or shortened messages. Token counts and generation time sum the values Ollama reports across the request, including summarization. The launcher saves the trace when the request ends. Use `/trace` after `--resume` to see it again. Both inspection commands run locally and stay out of the model's conversation.
- `/compact` summarizes earlier messages and keeps recent messages in context. Compaction also runs automatically during long tasks.
- `/reset` clears the active context. The local transcript retains earlier turns. `/exit` ends the session.

To try search in a checkout of this repo, enter these two lines at `you>`.

```text
Search for the literal "def run_turn(" and tell me which file and line define it.
/trace
```

The model can search without `--shell`. It supplies a case-sensitive literal and an optional directory, which defaults to the project root. Each match includes a workspace-relative path, a 1-based line number, and a text excerpt. Search skips hidden entries, common dependency and build directories, binary files, and files over 1 MiB. Each call returns up to 25 matching lines and reports when it reaches a scan or result limit. A narrower query or directory can help.

## Inspect and edit the system prompt

For an ordinary chat turn, the launcher sends your input as a user message. Its instructions go in a separate system message before the conversation history. When the model calls a tool, the launcher sends the result back in a follow-up message. The chat instructions live in two strings in the [launcher source](./localmodel).

- `SYSTEM` tells the model how to inspect files, request tools with JSON, and return a final answer.
- `SHELL_INSTRUCTIONS` adds the Bash, poll, and stop actions when you launch with `--shell`. In file-only mode the launcher adds the sentence `You have no shell tool.`

At `you>`, enter `/prompt` to see the exact system message for this session. To inspect both source strings from your terminal, run this command.

```bash
sed -n -e '/^SYSTEM = """/,/"""$/p' -e '/^SHELL_INSTRUCTIONS = """/,/"""$/p' "$(command -v localmodel)"
```

To edit the installed prompt, open Nano directly at the base instructions.

```bash
nano '+/SYSTEM = """' "$(command -v localmodel)"
```

Edit the prose inside the triple quotes. The shell instructions are directly below. Keep the JSON action names, fields, and `{"answer":"..."}` format so the launcher can process replies. Save with **Ctrl+O**, **Enter**, then exit with **Ctrl+X**. Restart `localmodel` in your project to load the edit. The launcher enforces workspace access and the `--shell` flag in Python.

Reinstalling overwrites the installed copy. To keep an edit in your checkout, run these commands from the cloned repository.

```bash
nano '+/SYSTEM = """' ./localmodel
install -Dm755 localmodel "$HOME/.local/bin/localmodel"
```

Other model inputs depend on the command. `/overview` sends a generated user request with file excerpts. Compaction uses a separate summarization prompt in `Conversation.context`. The startup check in `prepare` sends its own request for `{"answer":"ready"}` before chat begins.

## Resume a session

Run these commands in the same project directory. Bare `localmodel` starts a new session.

```bash
localmodel --sessions
localmodel --resume
localmodel --resume --shell
```

Resume loads the saved model by default. Pass `-m OWNER/REPO:QUANT` to switch models while keeping the conversation. The launcher waits for a new request. Shell jobs end with the old process, and recorded commands are never replayed.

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

The tests cover file tools, model selection, Bash jobs, session recovery, compaction, and grading. CI uses scripted model replies and requires real Bubblewrap isolation. Use `localmodel bench` for measurements on actual model weights. Set `LOCALMODEL_REQUIRE_SANDBOX_TEST=1` when running the tests locally to require the live isolation check.

## Cut a release

Keep changes under `Unreleased` in the changelog. For a release, set `VERSION` in `localmodel` and move the notes under a matching `## vX.Y.Z` heading. Use a patch bump for fixes and a minor bump for features. During 0.x development, call out breaking changes in a minor release. Merge the changes into `main` and wait for CI to pass.

From the updated `main` checkout, tag the tested commit and push the tag. CI checks the tag against the launcher version, reruns the suite, and publishes the executable with the changelog entry as its release notes.

```bash
tag="v$(./localmodel --version | cut -d' ' -f2)"
git tag -a "$tag" -m "localmodel $tag"
git push origin "refs/tags/$tag"
```
