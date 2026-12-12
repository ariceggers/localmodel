# localmodel

a linux terminal coding harness for local models. run it in a project to inspect and edit files, or benchmark a hugging face gguf model in disposable workspaces.

## install

on ubuntu 24.04 or ubuntu under wsl2, start with a working gpu driver. localmodel uses python 3.9+ and can install ollama on first use. benchmarks need bubblewrap with linux namespaces enabled. [full requirements](docs/reference.md#requirements)

```bash
sudo apt update
sudo apt install python3 git ca-certificates bubblewrap zstd
git clone https://github.com/ariceggers/localmodel.git
cd localmodel
```

## benchmark models

run the cli tracing, configuration diagnosis, and code repair tasks once each.

```bash
./localmodel bench -m bartowski/Qwen2.5-Coder-7B-Instruct-GGUF:Q4_K_M --runs 1 --output bench.json
```

open `bench.json` for scores, tool calls, and errors. `fail` means a graded task missed a requirement. `ungraded` means the runner could not score the attempt. repeat `-m` to compare models. [benchmark guide and aider comparison](benchmarks/README.md)

## start in a project

install the launcher from this checkout and put it on your path.

```bash
install -Dm755 ./localmodel "$HOME/.local/bin/localmodel"
export PATH="$HOME/.local/bin:$PATH"
```

run `localmodel` in the directory you want it to work in. at the `you>` prompt, select a model and inspect the project.

```text
/model bartowski/Qwen2.5-Coder-7B-Instruct-GGUF:Q4_K_M
/overview
/trace
```

`/model` downloads missing weights through ollama and runs a readiness check. file tools can edit the launch directory as your linux user. enable isolated bash with `/shell on`. from the terminal, `localmodel -m owner/repo:quant --test-only` downloads and checks a model. [backends](docs/reference.md#inference-backends) · [workspace permissions](docs/reference.md#working-in-a-project)

| command | purpose |
| --- | --- |
| `/models`, `/test` | list models or check the current selection. |
| `/diff`, `/review` | inspect git changes or request a read-only review. |
| `/repair file request` | repair a named file. |
| `/sessions`, `/resume`, `/compact` | restore a session or compact its history. |
| `/prompt`, `/trace` | inspect the system prompt or the last request’s tool calls. |
| `/help`, `/exit` | list commands or close the launcher. |

`localmodel update` installs the latest stable release. [updates](docs/reference.md#update-or-reinstall) · [storage](docs/reference.md#storage) · [editing the system prompt](docs/reference.md#inspect-and-edit-the-system-prompt) · [shell jobs](docs/reference.md#bash-jobs) · [mcp](docs/reference.md#connect-a-local-mcp-server) · [mit license](LICENSE)
