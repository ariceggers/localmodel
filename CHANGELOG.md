# Changelog

## Unreleased

## v0.2.0

- Open the interactive prompt before inference starts. Select a model, test it, switch shell permissions, browse sessions, resume, benchmark, and update with slash commands.
- Reuse a running Ollama server or install a verified, user-local Linux runtime automatically on first use.
- Connect LM Studio, llama.cpp, vLLM, and custom OpenAI-compatible servers. Save the backend alongside the model in project sessions.
- Document first-time Ollama and GPU setup, optional shell dependencies, and when session compaction runs.

## v0.1.0

First versioned release of the Linux launcher.

- Install or update the launcher with `localmodel update`, select a release with `localmodel update VERSION`, and check the installed version with `localmodel --version`.
- Download, test, and run Hugging Face GGUF models through Ollama. Compare models on three reproducible coding tasks with `localmodel bench`.
- Work in a project with file tools, literal search, and optional isolated Bash jobs. Inspect the active prompt and the last request's tool calls.
- Save, compact, and resume project sessions locally.
