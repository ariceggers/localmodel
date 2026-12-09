"""Run a real model through a whole-file write while another editor updates the file."""

import argparse
import os
from pathlib import Path
import runpy
import secrets
import tempfile
from unittest.mock import patch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model")
    parser.add_argument("--base", default="http://127.0.0.1:11434/v1")
    parser.add_argument("--empty-after-save", action="store_true",
                        help="Inject one empty server response after a successful write. Use real inference for recovery.")
    args = parser.parse_args()
    app = runpy.run_path(str(Path(__file__).resolve().parents[1] / "localmodel"))
    model = app["ServerModel"](args.base, args.model)
    perform = app["perform"]
    api = app["api"]
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "settings.txt"
        owner = "owner=" + secrets.token_hex(4)
        path.write_text("limit=1\n")
        changed = False
        saved = False
        injected = False

        def edit_after_read(root, call, **kwargs):
            nonlocal changed, saved
            result = perform(root, call, **kwargs)
            if not changed and call.get("action") == "read" and Path(call["path"]) == Path(path.name):
                path.write_text(f"limit=1\n{owner}\n")
                changed = True
            if call.get("action") in ("write", "edit") and result.get("ok"):
                saved = True
            return result

        def server(endpoint, payload, **kwargs):
            nonlocal injected
            if args.empty_after_save and saved and not injected and endpoint == "chat/completions":
                injected = True
                return {"choices": [{"message": {"role": "assistant", "content": ""}, "finish_reason": "stop"}]}
            return api(endpoint, payload, **kwargs)

        root = os.open(work, app["DIRECTORY"])
        trace = []
        try:
            # The other editor saves immediately after the first read. All file tools operate on disk.
            with patch.dict(app["run_turn"].__globals__, {"perform": edit_after_read, "api": server}):
                answer = app["run_turn"](model, root, None, app["Conversation"](),
                                         "Read settings.txt, then use the write tool to set limit=2. "
                                         "Keep all other lines and the final newline.", trace=trace)
        finally:
            os.close(root)
            print(trace, flush=True)
            print("File after trial:", repr(path.read_text()) if path.exists() else "(removed)", flush=True)
        assert changed and answer is not None, trace
        assert any(e.get("action") == "write" and e.get("read_required") for e in trace), trace
        assert path.read_text() == f"limit=2\n{owner}\n", path.read_text()
        if args.empty_after_save:
            assert injected and trace[-1].get("reason") == "empty reply after write", trace
            assert path.name in answer, answer
            print("PASS: model reported the saved file after the injected empty reply")
        print("PASS: rejected the stale write and preserved the other editor's change")


if __name__ == "__main__":
    main()
