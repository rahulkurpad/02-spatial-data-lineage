# Venue selection

Read on 2026-12-24 from public pages. Nothing here is a statement about acceptance chances. Prestige was not a criterion; the criteria were fit with the evidence the paper has (a mostly modeled workload with one observed metadata layer, one machine, one snapshot) and what a reviewer of that venue will accept as evidence.

## Primary: IEEE International Conference on eScience (eScience 2027 edition)

Why it fits.
- The 2026 call lists FAIR principles for data and workflows, reproducible and replicable eScience, scientific workflows, data management, and tools for scientific applications as topics ([call for papers, 2026 edition](https://easychair.org/cfp/eScience2026)). Lineage over versioned Earth-observation products with a reproducible artifact matches those topics.
- The 2026 call asks for full papers of 8 pages excluding references in the IEEE double-column conference format, with single-blind review. The manuscript is built in that format (`IEEEtran`, `conference`) and a build with the pinned engine checks its length (`anonymity_scan.md`, PDF facts).
- Reviewers there accept systems and reproducibility contributions with a narrow empirical claim, and the call asks for practical solutions and open challenges. The paper claims no more than that.
- Policy match: the 2026 call requires that AI-generated content be disclosed in the acknowledgements with the system named and the affected sections identified. The manuscript does this.
- Single-blind review means the named manuscript is the one to submit. The anonymous version is kept for any venue that turns out to be double-blind.

What is not verified. The official 2027 site (https://www.escience-conference.org/2027/, read 2026-12-30) gives September 28 to October 1, 2027, Anchorage, Alaska, but links no call for papers, and its registration page shows no 2027 fees.  The 2026 edition's submission deadline fell in May and June 2026, so a 2027 deadline in the same season is plausible but unconfirmed. Page limit, template, deadlines and AI policy of the 2027 call must be read when it is published.

What a reviewer will object to. Levels above L2 are modeled; real reprocessing appears in two of twelve region-years and its downstream impact depends on a modeled rule; the traceability records do not state processing derivations; four regions are few clusters for the nested intervals; the stores differ in runtime and durability; the two SPARQL servers ran on the same laptop with default settings and no server-side access control; the executed raster workflow is small. These are stated in the paper's limitations.

## Fallback: IEEE Access

Why it fits. IEEE Access is a multidisciplinary open-access journal whose review judges technical soundness and rapid publication, with an article processing charge ([IEEE Access](https://ieeeaccess.ieee.org/)). A study with a clearly bounded claim and a complete artifact is within what it reviews, and it is open for submission now, which the conference is not. IEEE's charges page lists USD 2,160 for IEEE Access for submission by 2026-12-31 ([APC list](https://open.ieee.org/for-authors/article-processing-charges/)); confirm the amount on the submission date. Submission guidelines ask for the IEEE Access template as a Word or LaTeX file plus a matching PDF ([guidelines](https://ieeeaccess.ieee.org/authors/submission-guidelines/)).

Cost to move. The manuscript must be reformatted to the IEEE Access template (the build here uses `IEEEtran`), and the paper can use more than 8 pages. The charge is an author cost that only the author can decide on, and a waiver or membership discount is the author's to check.

## Considered and not chosen

- **IEEE Journal of Selected Topics in Applied Earth Observations and Remote Sensing.** The journal is for applied remote-sensing papers, requires that experimental data be complete, single-blind, with an APC of USD 1,800 for manuscripts submitted from 2025 ([information for authors](https://www.grss-ieee.org/publications/jstars-information-for-authors/)). The paper observes only L0 to L2 and models the rest, so an applied-EO reviewer is likely to judge the evidence as not application-grade even with four regions and three years. Submit there only after a real processing log is analysed.
- **IEEE Transactions on Geoscience and Remote Sensing.** Same objection, with a higher bar for new methods than this paper offers.
- **IEEE Transactions on Knowledge and Data Engineering and other database venues.** They expect a new algorithm or a comparison against graph and spatial database servers at scale. Two local RDF servers (Oxigraph, GeoSPARQL Fuseki) were run on one machine; no property-graph or relational server was.
- **IEEE IGARSS.** Not checked for the 2027 call, and the 4-page format cannot carry the method and the limitations.
