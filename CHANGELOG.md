# Changelog

## Unreleased

## v0.4.0

- Preserve occupied move destinations and reject unseen or stale full-file writes.
- Track an explicit shell check and its file versions across compaction and resume. Inspect it offline with `/check` or `--check-status`.
- Grade the repair workflow against observed checks before and after the edit and report patch correctness separately.
- The benchmark grader checks the final workspace for unexpected entries, removals, type changes, and permission changes.
- Benchmark reports identify the code and inputs used. A trial error keeps its trace and allows the next task to run. Ctrl+C checkpoints the interrupted trial before exiting.

## v0.3.5

- Give small named repairs a numbered copy of the target when the prompt budget permits. The model can submit ordered line replacements in one atomic write after source and syntax checks.
- Report whether a repair edit changed the file. Leave identical contents untouched and stop repeated attempts to submit the same unchanged or invalid candidate.

## v0.3.4

- Offer verified line replacements after an exact edit misses the named repair target. Repeated misses at the same location now stop with a specific reason, including when reads intervene.
- Check Python syntax before saving file-tool edits and writes to a named `.py` repair target. Include the worker outcome and grading errors in comparison output.

## v0.3.3

- Add `/repair FILE REQUEST`. An unchanged target triggers one source read and retry, then an explicit unchanged outcome.
- Use the same completion check in the comparison runner, put the repair instruction after feedback, and record target reads and net edits. A manual GitHub workflow runs the three-pair suite with real 7B weights on CPU.

## v0.3.2

- Return a current source excerpt and a suggested read offset when an edit fails to match. After two mismatches on one file, require a fresh read before editing or overwriting it. Stop the request if the model repeatedly ignores the read.
- Rerun one benchmark client with `--tool localmodel` or `--tool aider`. Preserve the tool trace and token totals in comparison logs when localmodel stops a trial early.

## v0.3.1

- License localmodel under MIT and include the full notice in the standalone launcher.

## v0.3.0

- Inspect staged, unstaged, and untracked changes with `/diff`. Use `/review [focus]` for a read-only model review.
- Apply workspace conventions from `AGENTS.md` to each turn and inspect them with `/prompt`.
- Request JSON mode on compatible servers. Trace and stop after three consecutive malformed model replies.
- Connect a sandboxed stdio MCP tools server with `/mcp connect`. The repository includes a Python symbol lookup server.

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
