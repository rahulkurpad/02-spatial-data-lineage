# AI-assistance disclosure

This file is the long form of the Acknowledgment paragraph in the manuscript. The eScience 2026 call asks for AI-generated content to be disclosed in the acknowledgements, with the system identified and the affected sections stated ([call](https://easychair.org/cfp/eScience2026)). IEEE's submission policy page was named there; this file follows that scope.

## System

Kiro, an agentic AI coding assistant. The underlying model was selected dynamically and varied. Model identifiers and versions were not recorded, and no claim about them is made.

## What it did

| Material | Level of AI use |
|---|---|
| Source code (`src/spatial_lineage/`) | Generated and revised by the assistant under direction |
| Tests (`tests/`) | Generated and revised by the assistant |
| Experiment, statistics, report and reproduction scripts (`src/spatial_lineage/bench/`, `scripts/`, `submission/`) | Generated and revised by the assistant; these produce every number, table and figure in the manuscript |
| Manuscript text (all sections) and supplement | Drafted and revised by the assistant; to be edited by the author |
| Bibliography and `paper/CITATION_VERIFICATION.md` | Entries and checks prepared by the assistant against Crossref and publisher or standards pages |
| Figures | Produced by plotting scripts (matplotlib) from the raw results. No generative image model was used |
| Submission documents | Drafted by the assistant for the author to review |

## What the author did

The author set the research direction, supplied the review findings that this revision addresses, and takes responsibility for the content. The assistant is not an author and is not on the author list.

## Needs the author's confirmation before submission

The manuscript says in the author's voice that the author reviewed the results and the text. The assistant cannot verify that, so the author must either do so and keep the sentence, or change it:

1. The author reviewed the generated code, results and text.
2. The author checked the reported numbers against `results/` and ran `scripts/check_claims.py`.
3. The author edited the AI-drafted text into their own words where the venue expects that.
