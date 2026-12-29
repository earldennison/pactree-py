# Indexed read-handle search

`pactree.open_handle(path, branch_id=None)` exposes the Rust pinned-snapshot
search APIs directly. These methods do not open a `ContextTree` or replay a
ledger. Results are native Python dictionaries/lists using Rust serde field
names; byte vectors are `list[int]` (decode with `bytes(data).decode("utf-8")`).

```python
handle.search_selector_eligibility(selector, allow_expensive_selector=False)
handle.search_source_page(
    after_ordinal=None, max_components=256, max_metadata_bytes=1048576,
)
handle.read_search_field(locator, max_bytes)
handle.hydrate_search_hits(hits, max_total_bytes)
```

- Eligibility: `{total_components, eligible_components, eligible_ordinals,
  execution_plan}`. Ordinal zero is the context root and is included in this
  total. Selector syntax and execution plans are Rust-owned. Opting into an
  expensive selector can return `unsupported_for_snapshot`; it does not execute
  a fallback or make empty eligibility proof of no matches.
- Source page: `{total_components, components, next_ordinal}`. This total
  excludes the root. Components have `{ordinal, component_id, parent_id,
  component_type, role, tool_name, tool_call_id, success, cycle, fields}`;
  each field descriptor is `{field, is_json}`. Metadata has no field payloads.
  Pass the returned exclusive `next_ordinal` to continue; `None` means done.
- Field locator: `{component_id, field, offset}`. Offset is a byte offset, not
  a character index. The field page is `{locator, data, next_offset}`;
  `next_offset=None` means done. Rust preserves UTF-8 boundaries; a budget too
  small for the next code point may return an empty page with unchanged offset.
- Hit locator: `{component_id, field, offset, max_bytes}`. Hydration returns
  `[{component_id, field}]`, where `field` is the field-page shape above. Each
  hit is capped by its own byte limit and the remaining total budget.

Source row limits are 1–4096; metadata, field, and total hydration byte budgets
are 1–16 MiB. Rust rejects invalid limits and missing components/fields through
the existing `PactError` hierarchy. Malformed locator mappings raise
`PactInvalidInput`; integer conversion errors retain the standard native binding
behavior. Closed handles raise `PactError`. Reads remain pinned until `refresh()`.
