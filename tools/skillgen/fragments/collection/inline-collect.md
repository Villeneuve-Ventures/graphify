**Step B3 - Collect, cache, and merge**

Validate the current inline aggregate. B3 requires one response for every
dispatched source, explicit completion and its own full read coverage. It
checks source bytes against B0 and keeps all record ownership scoped to each
response's assigned files. A missing response, incomplete read, or stale batch
stops collection before semantic cache saving or Part C. Inspect the error and
retry from B0. A full successful read can produce empty results that the
cache will replay. PDFs, office files and remote document links use the host's
read evidence for this build and stay uncached because B3 cannot verify their
coverage from the local text bytes.

@@INLINE_SERIAL_NOTE@@
```bash
"$(cat graphify-out/.graphify_python)" -E -P -B -c '
import sys
from pathlib import Path
from graphify.inline_semantic import collect_inline_semantic
collect_inline_semantic(Path("graphify-out"), Path(sys.argv[1]), allow_serial=@@INLINE_ALLOW_SERIAL@@)
' "SPEC_PATH"
```

Continue to Part C only after B3 succeeds. B3 writes
`graphify-out/.graphify_semantic.json` even on an all-cached run.
