# Lore source

Curated by the author of this project from public sources (2026-11-17). Every entry keeps its source URL. `anti_ai_voice_anchors.json` holds original writing notes for each character.

| File | Upstream path | Contents |
| --- | --- | --- |
| character_profiles.json | research/character_lore/character_profiles.json | Canon character profiles and their source URLs |
| canon_relationships.json | research/character_lore/canon_relationships.json | Directed facts, phase order, spoiler tiers and evidence |
| core_callnames.json | research/character_lore/core_callnames.json | Curated directed call-name entries, based on the community index |
| persona_and_address_modes.json | research/character_lore/persona_and_address_modes.json | Documented modes and context |
| callname_source_index.json | research/character_lore/callname_source_index.json | Source and coverage index |
| coverage_gaps_and_review_queue.json | research/character_lore/coverage_gaps_and_review_queue.json | Unresolved lore questions |

The checker adapts `ops/lore_guard.py`. A fuller local call-name index is optional and read in place at runtime. No phase or call name is inferred for storage. Known contradictions can reject writer operations. Unknown facts and human subtitle edits surface as review notes.
