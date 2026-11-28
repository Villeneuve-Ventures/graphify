**Step B0 - Check extraction cache first**

SPEC_PATH is the absolute path of the shipped `references/extraction-spec.md`
beside this SKILL.md. Replace the final argument below and in B3 with that
same shell-quoted path. Append `--deep` to the B0 command for a deep run.
The mode, prompt and source bytes identify the cache entry.

```bash
"$(cat graphify-out/.graphify_python)" -E -P -B -c '
import sys
from pathlib import Path
from graphify.inline_semantic import prepare_inline_semantic
prepare_inline_semantic(Path("graphify-out"), Path(sys.argv[1]), deep=sys.argv[2:] == ["--deep"])
' "SPEC_PATH"
```

Only dispatch subagents for files listed in `graphify-out/.graphify_uncached.txt`.
If all files are cached, skip B1 and B2 and still run Step B3 to write Part C's
input. B0 clears stale results and writes the current `batch_id` to
`graphify-out/.graphify_inline_batch.json`.
