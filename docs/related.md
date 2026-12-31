# Where this fits

The same question can span several sessions. A single session can contain several unrelated questions. That makes an individual quote, attached to an explicit question key, a useful unit of evidence.

## Existing open-source tools

The comparison below uses published documentation and release notes checked on 2026-12-28. Each release is a maintenance signal, with no claim about future support or feature parity. None of these projects is a dependency.

| Project | License and maintenance evidence | What can be reused |
| --- | --- | --- |
| Agent History | MIT · 0.1.0-alpha.3 | Incremental local indexing and exact-text search can locate a question or reply. A search result alone cannot establish which promise “I take that back” refers to. |
| [Origin](https://github.com/openlinkos/origin/blob/master/docs/architecture.md) | [MIT](https://github.com/openlinkos/origin/blob/master/LICENSE) · [0.7.1](https://github.com/openlinkos/origin/blob/master/CHANGELOG.md) | Already provides an arrival-ordered feed, provenance, proposed entries and revision history. Its work threads connect sessions. A question key can select individual statements from several threads. |
| [Graphiti](https://github.com/getzep/graphiti) | [Apache-2.0](https://github.com/getzep/graphiti/blob/main/LICENSE) · [1.0.1](https://github.com/getzep/graphiti/releases/tag/v1.0.1) | Maintains temporal facts, traces them to episodes and can infer when facts cease to apply. Useful if automatic extraction and graph queries justify a model and a graph store. |

## Optional downstream use

If an archive already supplies stable references and a change feed, keep it as the source of truth. An adapter could select approved user and assistant quotes, preserve stable IDs, and append reviewed annotations to a dedicated feed. Keep a local mapping to the original message if IDs need encoding. An adapter must carry forward late records, handle edits and deletions explicitly, and advance its own checkpoint only after durable delivery.

This CLI covers just the next step. Given those annotations, it answers which user position is supported, what changed since a reader's cursor, and which statements remain in conflict. It cannot turn arbitrary search output into verified changes. There is no direct integration or compatibility test with any of the tools above.
