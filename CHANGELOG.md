# Changelog

## Unreleased

- Validate model edits and writes that omit replacement text before dispatch. Explain the missing field and stop after three consecutive invalid replies.
- Keep numbered edits available after a complete read of a small repair target. Validate the submission against that read.
- Confirm the saved contents before reporting a named repair as complete. Record concurrent replacements in the request trace.
- Keep named repairs from duplicating existing lines when an exact edit matches only part of the proposed block.

- Offer checked line replacements in ordinary edits. After repeated mismatches and a reread, request one replacement against the displayed lines. Bound repeated misses and show both paths when a move source is missing.

- Restore the result of a completed move, directory creation, or deletion when a process stops before the model receives it.

- Preserve occupied move destinations, including when two moves race for the same name.
- Distinguish a failing check repaired by an edit from a check that already passed. Mark request completion as unconfirmed when an empty model reply after a save ends in a status report.

- Add `/shell ask` to review model-proposed Bash commands individually. Record each decision in the request trace and stop the turn on denial.

- Recover a completed file operation from the journal when its tool result was interrupted before reaching the conversation.

- Return to the interactive prompt on Ctrl+C during model inference. Keep completed tool actions and the interrupted outcome in the session.

- Recover an empty reply immediately after a successful write or edit with one tool-free status request. Record the attempt and include usage from the empty response.
- Retry an empty generation after a file read once, using the recorded data and the existing tool permissions. Include the server's finish reason in the trace.

- Report the last completed file write when a later step fails. Keep the failure and the recorded write available after resume.

- Allow longer inference waits with `LOCALMODEL_CHAT_TIMEOUT`. A timed-out chat request reports the active timeout.

- Require a current, complete view before the file tool replaces an existing file. Preserve competing file creations and recheck existing files before publishing an edit.

- Retain the command, check output, and pending verification in the model-visible history of a checked repair, including after an interrupted session.

- Open a saved session or start isolated Bash without loading a model. The first model request runs the readiness check.

- Limit checked repair retries to implicated functions and unresolved proposals when the failure identifies a function. Stop if the checked file changes outside the scoped edit.

- Preserve completed tool events across a killed session or timed-out benchmark worker. A resumed trace distinguishes interrupted work from a completed repair.

- Add an optional sandboxed check to `/repair`. Rerun it on saved edits, expose failures in `/trace`, and report whether the check passed.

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
