# Citation verification log

Checked on 2026-12-23. Method per entry: bibliographic metadata copied from a registry or the
publisher/standards body page, never from memory. Standards text is cited, not reproduced.

Registry used for DOIs: the Crossref REST API (`https://api.crossref.org/works/<DOI>`). Each DOI was also
resolved through `https://doi.org/<DOI>`; the final host is listed. Publisher sites that return HTTP 403 to
scripted clients (ACM, T&F, Emerald) still resolve to the expected publisher domain; for those the Crossref record is the
checked metadata source.

## Standards and specifications

| Key | Source fetched | Confirmed | Outcome |
|---|---|---|---|
| `prov_dm` | https://www.w3.org/TR/prov-dm/ | W3C Recommendation 30 April 2013; editors Luc Moreau, Paolo Missier; latest version is this one | VERIFIED |
| `prov_o` | https://www.w3.org/TR/prov-o/ | W3C Recommendation 30 April 2013; editors Timothy Lebo, Satya Sahoo, Deborah McGuinness (the early brief attributed it to Moreau et al.; corrected) | VERIFIED |
| `prov_constraints` | https://www.w3.org/TR/prov-constraints/ | W3C Recommendation 30 April 2013; editors James Cheney, Paolo Missier, Luc Moreau; defines validity of PROV instances | VERIFIED |
| `iso19115_1` | iso.org catalogue pages 53798, 73118, 80275 | Title "Geographic information - Metadata - Part 1: Fundamentals"; Amendment 1 published 2018 and Amendment 2 published 2020 per the catalogue entries. Direct page fetch returned HTTP 403 (bot protection), so these were confirmed from search-engine snippets of the iso.org URLs, not from a rendered page | VERIFIED with this caveat; the paper does not state the standard's current lifecycle stage |
| `iso19157_1` | https://committee.iso.org/sites/tc211/home/standards-in-action/presentation-archive/2023-10-09-new-standard-iso-1915.html and iso.org page 78900 snippet | ISO 19157-1:2023 "Geographic information - Data quality - Part 1: General requirements"; announced by ISO/TC 211 on 2023-10-09; replaces the 2013 edition per the BSI adoption preview (webstore.ansi.org preview of BS EN ISO 19157-1:2023) | VERIFIED (iso.org page itself not fetchable, see above) |
| `ogc_geosparql` | https://www.ogc.org/standards/geosparql/ | GeoSPARQL version 1.1, OGC document 22-047r1 (and 1.0, 11-052r4); OGC Implementation Standard | VERIFIED |
| `openlineage` | https://openlineage.io/docs/spec/object-model | Object model with Job, Run, Dataset and run-state events | VERIFIED (web documentation, no version number) |
| `sqlite_with` | https://www.sqlite.org/lang_with.html | recursive common table expressions walk trees and graphs; compound select with UNION/UNION ALL | VERIFIED |
| `sqlite_rtree` | https://www.sqlite.org/rtree.html | R*Tree virtual table; min/max pairs stored as 32-bit floats (this is why the baseline re-checks exact extents after the R-tree probe); cites Guttman 1984 pp. 47-57 | VERIFIED |

## Journal and proceedings papers

| Key | Crossref DOI record | doi.org resolves to | Outcome |
|---|---|---|---|
| `herschel2017` | VLDB J. 26(6):881-906, 2017 | link.springer.com | VERIFIED |
| `simmhan2005` | SIGMOD Record 34(3):31-36, 2005 | dl.acm.org | VERIFIED |
| `buneman2001` | LNCS, ICDT 2001, pp. 316-330 (Crossref lists the third author's name fields swapped; correct form is Wang-Chiew Tan) | link.springer.com | VERIFIED |
| `green2007` | PODS 2007, pp. 31-40 | dl.acm.org | VERIFIED |
| `cheney2009` | Found. Trends Databases 1(4):379-474, 2009 | emerald.com (403 to scripts) | VERIFIED |
| `davidson2008` | SIGMOD 2008, pp. 1345-1350 | dl.acm.org | VERIFIED |
| `missier2013` | EDBT 2013, pp. 773-776 | dl.acm.org | VERIFIED |
| `lanter1991` | Cartography and GIS 18(4):255-261, 1991 | tandfonline.com (403 to scripts) | VERIFIED via Crossref |
| `lanter1994` | Cartography and GIS 21(2):91-98, 1994 | tandfonline.com (403 to scripts) | VERIFIED via Crossref |
| `di2013` | IEEE TGRS 51(11):5082-5089, 2013 | ieeexplore.ieee.org/document/6517971 | VERIFIED |
| `closa2019` | IGARSS 2019, pp. 4253-4256 | ieeexplore.ieee.org/document/8898350 | VERIFIED |
| `sadiq2026` | Remote Sensing 18(21):3737, 2026; MDPI page fetched: article type Systematic Review, dated 30 October 2026 | mdpi.com/2072-4292/18/21/3737 | VERIFIED |
| `danger2015` | Future Gener. Comput. Syst. 49:8-27, 2015 | linkinghub.elsevier.com | VERIFIED |
| `cadenhead2011` | CODASPY 2011, pp. 133-144 (an earlier guessed DOI resolved to an unrelated paper and was discarded) | dl.acm.org (403 to scripts) | VERIFIED via Crossref |
| `goguen1982` | IEEE S&P 1982, DOI 10.1109/SP.1982.10014; Crossref page range is not reliable, so none is cited | ieeexplore.ieee.org/document/6234468 | VERIFIED (title, authors, venue, year) |
| `angles2017` | ACM Comput. Surv. 50(5), 2017 | dl.acm.org | VERIFIED |
| `erling2015` | SIGMOD 2015, pp. 619-630 | dl.acm.org | VERIFIED |
| `akidau2015` | PVLDB 8(12):1792-1803, 2015 | dl.acm.org (403 to scripts) | VERIFIED |
| `guttman1984` | SIGMOD 1984; page range 47-57 per the SQLite R*Tree documentation (Crossref lists a start page only) | dl.acm.org | VERIFIED |
| `efron1979` | Ann. Statist. 7(1):1-26, 1979 | projecteuclid.org | VERIFIED |
| `georges2007` | OOPSLA 2007, pp. 57-76 | dl.acm.org | VERIFIED |
| `hoefler2015` | SC 2015, pp. 1-12 | dl.acm.org | VERIFIED |

## Candidates dropped

- Braun, Shinnar and Seltzer, "Securing provenance" (HotSec 2008): not found in Crossref and no publisher
  page was reachable; dropped.
- A guessed DOI for the CODASPY paper (10.1145/1943513.1943536) resolved to an unrelated paper; replaced by the
  correct DOI above.
- Crossref returned shorter titles for Erling et al. and Akidau et al. than the full published titles. The
  bibliography uses the Crossref titles.

## What is not claimed

No statement in the paper relies on the full text of ISO 19115-1 or ISO 19157-1. They are cited as the
standards that define lineage and data-quality metadata for geographic information, based on their catalogue
titles and scope statements.

## Added for the Earth-observation revision (checked 2026-12-23)

Journal and proceedings entries below were fetched from the Crossref REST API (title, authors, venue, year, volume,
pages) and the titles were completed from the Crossref subtitle where the registry splits them.

| Key | Source | Outcome |
|---|---|---|
| `francis2018` | doi 10.1145/3183713.3190657 | VERIFIED, SIGMOD 2018 pp. 1433-1445 |
| `kyzirakos2012` | doi 10.1007/978-3-642-35176-1_19 | VERIFIED, ISWC 2012 pp. 295-311 |
| `battle2012` | doi 10.3233/SW-2012-0065 | VERIFIED, Semantic Web 3(4) pp. 355-370 |
| `gehani2012` | doi 10.1007/978-3-642-35170-9_6 | VERIFIED, Middleware 2012 pp. 101-120 |
| `pimentel2017` | doi 10.14778/3137765.3137789 | VERIFIED, PVLDB 10(12) pp. 1841-1844 |
| `drusch2012` | doi 10.1016/j.rse.2011.11.026 | VERIFIED, Remote Sens. Environ. 120 pp. 25-36 |
| `roy2014` | doi 10.1016/j.rse.2014.02.001 | VERIFIED, Remote Sens. Environ. 145 pp. 154-172 |
| `mainknorn2017` | doi 10.1117/12.2278218 | VERIFIED, SPIE 10427 |
| `stac_spec` | https://stacspec.org | web page, access date recorded |
| `eu1159_2013` | https://eur-lex.europa.eu/eli/reg_del/2013/1159/oj | fetched; recital 5 states access to Sentinel data should be free, full and open |
| `usgs_landsat_policy` | USGS FAQ page | fetched; states there are no restrictions on Landsat data downloaded from the USGS and requests a source statement |
| `iso19115_3_schema` | https://schemas.isotc211.org/19115/-3/mrl/1.0/lineage.xsd and lineageImagery.xsd | fetched; element names in the mapping table are read from these schemas, not from the ISO standard text |

PROV-CONSTRAINTS constraint numbers and names used by the checker (22, 24, 30, 33, 34, 37, 41, 42, 50, 52, 55) were
read from https://www.w3.org/TR/prov-constraints/.

The ISO 19115-1 and ISO 19157-1 entries keep the caveat above. The revised paper states no edition or amendment details
for them; the lineage element mapping rests on the public ISO 19115-3 implementation schema only.

## Added for the review revision (checked 2026-12-23)

| Key | Source | Outcome |
|---|---|---|
| `prov_json` | https://www.w3.org/Submission/2013/SUBM-prov-json-20130424/ | fetched; W3C Member Submission of 24 April 2013, authors Huynh, Jewell, Keshavarz, Michaelides, Yang, Moreau (University of Southampton) |
| `stac_grid` | https://raw.githubusercontent.com/stac-extensions/grid/main/README.md | fetched; the extension defines `grid:code` with an MGRS section; identifier `https://stac-extensions.github.io/grid/v1.1.0/schema.json` |
| `roy2014` | Crossref 10.1016/j.rse.2014.02.001 | the registry lists the fourth author's name fields swapped; corrected to Woodcock, C.E. |
| `mainknorn2017` | Crossref 10.1117/12.2278218 | re-fetched; SPIE 10427, article 3, 2017 |
| `drusch2012` | Crossref 10.1016/j.rse.2011.11.026 | re-fetched; volume 120, pages 25-36 |

`ogc_features` was removed because nothing cites it. The remaining entries are all cited in the paper or supplement.

## Added 2026-12-24 (Earth-observation provenance and platform related work)

Metadata copied from the Crossref record of each DOI (`https://api.crossref.org/works/<DOI>`); the DOI was also resolved through `https://doi.org/`. The text of these papers was not read for this revision; the manuscript states only what the title and venue support.

| Key | DOI | Crossref title | Venue, year | doi.org host | Outcome |
|---|---|---|---|---|---|
| `tilmes2008` | 10.1007/978-3-540-89965-5_23 | Provenance Tracking in an Earth Science Data Processing System | Lecture Notes in Computer Science, 2008 | publisher page refused the scripted request (HTTP 503); Crossref record is the checked source | VERIFIED (Crossref record) |
| `tilmes2010` | 10.1007/s12145-010-0046-3 | Tracking provenance of earth science data | Earth Science Informatics, 2010 | publisher page refused the scripted request (HTTP 503); Crossref record is the checked source | VERIFIED (Crossref record) |
| `yuan2013` | 10.1109/tgrs.2013.2249523 | A Linked Data Approach for Geospatial Data Provenance | IEEE Transactions on Geoscience and, 2013 | ieeexplore.ieee.org | VERIFIED (Crossref record) |
| `yue2011` | 10.1109/igarss.2011.6050061 | A provenance framework for Web geoprocessing workflows | 2011 IEEE International Geoscience , 2011 | ieeexplore.ieee.org | VERIFIED (Crossref record) |
| `yue2014` | 10.1109/igarss.2014.6947490 | Granularity of geospatial data provenance | 2014 IEEE Geoscience and Remote Sen, 2014 | ieeexplore.ieee.org | VERIFIED (Crossref record) |
| `gorelick2017` | 10.1016/j.rse.2017.06.031 | Google Earth Engine: Planetary-scale geospatial analysis for everyone | Remote Sensing of Environment, 2017 | linkinghub.elsevier.com | VERIFIED (Crossref record) |
| `lewis2017` | 10.1016/j.rse.2017.03.015 | The Australian Geoscience Data Cube — Foundations and lessons learned | Remote Sensing of Environment, 2017 | linkinghub.elsevier.com | VERIFIED (Crossref record) |
| `schramm2021` | 10.3390/rs13061125 | The openEO API–Harmonising the Use of Earth Observation Cloud Services | Remote Sensing, 2021 | www.mdpi.com | VERIFIED (Crossref record) |
| `claverie2018` | 10.1016/j.rse.2018.09.002 | The Harmonized Landsat and Sentinel-2 surface reflectance data set | Remote Sensing of Environment, 2018 | linkinghub.elsevier.com | VERIFIED (Crossref record) |
| `dwyer2018` | 10.3390/rs10091363 | Analysis Ready Data: Enabling Analysis of the Landsat Archive | Remote Sensing, 2018 | www.mdpi.com | VERIFIED (Crossref record) |
| `gascon2017` | 10.3390/rs9060584 | Copernicus Sentinel-2A Calibration and Products Validation Status | Remote Sensing, 2017 | www.mdpi.com | VERIFIED (Crossref record) |
| `wilkinson2016` | 10.1038/sdata.2016.18 | The FAIR Guiding Principles for scientific data management and steward | Scientific Data, 2016 | publisher page refused the scripted request (HTTP 503); Crossref record is the checked source | VERIFIED (Crossref record) |
| `giuliani2017` | 10.1080/20964471.2017.1398903 | Building an Earth Observations Data Cube: lessons learned from the Swi | Big Earth Data, 2017 | publisher page refused the scripted request (HTTP 403); Crossref record is the checked source | VERIFIED (Crossref record) |

A first guess at the DOI of the Australian Geoscience Data Cube paper resolved to an unrelated paper (PRI and photosynthesis) and was replaced after a Crossref title search.

Author lists with more than six names are truncated to six followed by 'and others' in `references.bib`; the other fields are unchanged.

## Added on 2026-12-24

| Key | Source fetched | Confirmed | Outcome |
|---|---|---|---|
| `sparql11` | https://www.w3.org/TR/sparql11-query/ | Title "SPARQL 1.1 Query Language"; W3C Recommendation 21 March 2013; editors Steve Harris and Andy Seaborne | VERIFIED |
| `rdflib` | https://github.com/RDFLib/rdflib (README DOI badge) and https://zenodo.org/api/records/6845245 | Concept DOI 10.5281/zenodo.6845245, title "RDFLib", first four creators Krech, Grimnes, Higgins, Hees; version used read from the installed package (7.6.0) | VERIFIED |
| `oxigraph` | https://github.com/oxigraph/oxigraph (README, Cargo.toml) and https://pyoxigraph.readthedocs.io/en/stable/ | Repository title "SPARQL graph database"; author field names Thomas Pellissier Tanon; dual Apache-2.0/MIT licence; documentation page for pyoxigraph 0.5.14, the version used | VERIFIED (software, no DOI in the README) |
| `cdse_trace` | https://dataspace.copernicus.eu/analyse/traceability and https://trace.dataspace.copernicus.eu/api/v1/openapi.json | Page title "Traceability"; service tracks products "from creation, to archival, to obsolescence"; event enumeration CREATE, COPY, DELETE, OBSOLETE in the OpenAPI schema | VERIFIED |
| `eu1159_2013` (re-read) | https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:32013R1159 | Art. 2(c) and 2(d): dedicated data include "their metadata"; Art. 3: free, full and open access | VERIFIED, supports the metadata claim in the paper |

## Added on 2026-12-30

| Key | Source fetched | Confirmed | Outcome |
|---|---|---|---|
| `jena_geosparql` | https://jena.apache.org/documentation/geosparql/geosparql-fuseki.html | Page title "Apache Jena - GeoSPARQL Fuseki"; `--loopback` "The server only accepts local host loopback requests. Default: true"; updates "will not be applied to inferencing and spatial indexes until the server restarts (any default or specified spatial index file must not exists to trigger building)"; jar version used read from Maven Central (5.6.0) | VERIFIED |
| `earthsearch` | https://element84.com/earth-search/ | Page title "Earth Search • Element 84"; the item JSON files read by `scripts/fetch_raster_inputs.py` name the collection `sentinel-2-l2a` | VERIFIED |
| `s2_processing` | https://sentiwiki.copernicus.eu/web/s2-processing | Page title "S2 Processing"; Table 1: processing baseline 05.00 (Collection-1) covers acquisitions 4 July 2015 to 31 December 2021 and generalises the baseline 04.00 improvements, including the product format "with radiometric offset", to the historical archive | VERIFIED |
| `gdal` | https://zenodo.org/api/records/5884351 | Concept DOI 10.5281/zenodo.5884351 resolves to the latest GDAL record; title "GDAL"; first creators Rouault and Warmerdam; the version used (3.12.2) read from the installed rasterio wheel | VERIFIED |
| `rasterio` | https://github.com/rasterio/rasterio and its `pyproject.toml` | Page title "Rasterio reads and writes geospatial raster datasets"; `authors` lists Sean Gillies; the version used (1.5.2) read from the installed package | VERIFIED (software, no DOI used) |
