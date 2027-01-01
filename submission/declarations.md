# Declarations

Items marked **Author to confirm** are statements only the author can verify. The assistant that prepared this file cannot.

**Originality and prior publication.** The manuscript reports original work. To the knowledge recorded in this repository it has not been published and is not under review elsewhere. **Author to confirm** that it was not posted to a public server or submitted elsewhere, and check the target venue's rule on concurrent submission.

**Authorship.** One author, Rahul Kurpad, independent researcher. No AI system is an author. AI assistance is disclosed in the manuscript's acknowledgment and in `ai_disclosure.md`.

**Funding.** None received for this work. **Author to confirm.**

**Competing interests.** None declared in this draft. The work is personal, independent research done with public literature, public metadata and synthetic data. **Author to confirm** that no employer or other party has a claim on the work, or on the author's time and equipment for it, and that any approval the author's own terms require has been obtained. This file makes no statement about the author's employment terms.

**Data and materials.** The Earth-observation workloads are built from public STAC item metadata for four regions and three years (identifiers, footprints, acquisition and processing attributes; no imagery and no asset links) and from public Copernicus traceability records (product names, hashes, input component names, events and obsolescence codes; signatures and file lists removed). An executed raster workflow reads twelve small public Sentinel-2 L2A image windows (about 1 MB, copied without resampling). Terms: Sentinel data are free, full and open under Commission Delegated Regulation (EU) No 1159/2013; USGS states that Landsat data carry no restrictions on use or redistribution. A source statement is requested and given in `data/README.md`. Everything else is synthetic and generated from integer seeds. No personal data, human subjects or animals are involved. No credentials or secrets are stored in the repository.

**Licences.** Code Apache-2.0 (`../../LICENSE`). The snapshot keeps the upstream terms. The venue may require the author to grant IEEE copyright or a licence on acceptance, which applies to the manuscript text and not to the code or data.

**Ethics.** The access-control experiments run only against the author's own in-process prototype with synthetic labels. No external service was probed, and no restricted data exist in the study; the restricted zone is a modeled label.

**Anonymization.** `manuscript_anonymous.pdf`, `supplement_anonymous.pdf` and `source_anonymous.zip` contain no author name, e-mail, ORCID or repository URL, and the PDF metadata has no author field (`anonymity_scan.md`). The git history carries the author's name and e-mail, so an anonymous artifact must be shared without history.

**Reproducibility.** The reported full run started from a clean committed tree. See `data_code_statement.md` and the manuscript's reproducibility section for what the recorded hash covers. Timings are from one machine and vary with hardware.
