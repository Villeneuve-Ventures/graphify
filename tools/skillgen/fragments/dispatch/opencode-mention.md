**Step B2 - Dispatch ALL subagents in a single message (OpenCode)**

> **OpenCode platform:** Uses `@mention` dispatch instead of the Agent tool. All mentions in a single message run in parallel.

Dispatch one `@mention` per chunk — ALL in the same response:

```
@agent Chunk CHUNK_NUM of TOTAL_CHUNKS: [extraction prompt with FILE_LIST, CHUNK_NUM, TOTAL_CHUNKS, DEEP_MODE substituted]

@agent Chunk 2 of TOTAL_CHUNKS: [next chunk]
```

Wait for all agents to return their JSON inline.

@@INLINE_STAGE@@

If direct staging cannot be used for these valid responses, the parent may
stage each as a regular numbered file `graphify-out/.graphify_chunk_NN.json`.
Each file contains the corresponding chunk object, with its own top-level
`batch_id` in addition to `files` and `result`. Read each file back and
register its numbered basename in the current
`graphify-out/.graphify_completed_chunks.json`, in the form
`{"batch_id":"current B0 batch_id","chunks":[".graphify_chunk_01.json"]}`.
Run the same B3 command. This fallback still requires a valid result for every
source.

Subagent prompt template:

See `references/extraction-spec.md` for the exact subagent prompt (JSON schema, node-ID rules, confidence rubric, hyperedge, and vision rules). Load it only here, only when at least one chunk holds a doc, paper, or image; a pure-code corpus has skipped Part B and never reads it. Pass each agent that prompt verbatim with FILE_LIST, CHUNK_NUM, TOTAL_CHUNKS, and DEEP_MODE substituted.
