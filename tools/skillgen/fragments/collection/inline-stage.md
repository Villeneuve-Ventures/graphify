Keep the parent-assigned file list for each dispatch. For each response, keep
the original JSON object with its record lists, `completed_sources`,
`coverage`, `viewed_images` and any failure or partial markers. Check the
worker's completion report against its observed full reads when the host
exposes the read trace. If a subagent fails, returns no result or invalid
JSON, or reports a partial/truncated response, stop before Step B3, cache
saving, or Part C. Keep the failed responses for diagnosis. Empty record lists
are valid only with completion and read evidence for the assigned sources.

Stage all current responses together with a JSON serializer in the regular
file `graphify-out/.graphify_inline_results.json`, in this shape:

```json
{"batch_id":"current B0 batch_id","chunks":[{"files":["absolute parent-assigned file path"],"result":{"nodes":[],"edges":[],"hyperedges":[],"completed_sources":["absolute parent-assigned file path"],"coverage":{"absolute parent-assigned file path":42},"viewed_images":[],"input_tokens":0,"output_tokens":0}}]}
```

Use the host's measured token counts if available. Treat numeric zero
placeholders as unavailable usage. Keep the original source declarations and
coverage alongside the records. Run Step B3 on the staged aggregate.
