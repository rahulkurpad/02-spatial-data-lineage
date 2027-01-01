# Earth-observation inputs

Sections 1 to 3 hold public metadata only: identifiers, footprints, acquisition and processing attributes, and
traceability events. Section 4 holds small public image windows (about 1 MB in total) used by the executed raster
workflow. There is no credential and no personal data.

## 1. Original snapshot: Bavaria, 2024

`eo_snapshot.json` holds public STAC item metadata for one area and one year.

| Source | Collections | Terms |
|---|---|---|
| Copernicus Data Space Ecosystem STAC | sentinel-2-l1c, sentinel-2-l2a | Copernicus Sentinel data are free, full and open: Commission Delegated Regulation (EU) No 1159/2013, https://eur-lex.europa.eu/eli/reg_del/2013/1159/oj (Art. 2(c) and 2(d) cover the data's metadata) |
| USGS Landsat STAC | landsat-c2l1, landsat-c2l2-sr | No restrictions on use or redistribution; a source statement is requested: https://www.usgs.gov/faqs/are-there-any-restrictions-use-or-redistribution-landsat-data |

Query: area of interest 11.0-12.6 E, 47.7-48.5 N, 2024-01-01 to 2024-12-31, produced by `../scripts/fetch_eo_snapshot.py` (retrieval time in the file).

Retrieved: 2026-12-23. SHA-256 of `eo_snapshot.json`: `f20f55226a7c3bd4fa2bcd71555bb0751a9f46e0c666ffe8bfbea2bac82d73d5`. This file is unchanged and is also the Bavaria 2024 region-year of section 2.

## 2. Regions and years: `eo_regions/`

`eo_regions/<region>_<year>.json.gz` (gzip with a fixed header) holds the same fields from the same two sources and
collections for 4 regions and 3 years, written by `../scripts/fetch_eo_regions.py` on 2026-12-24. Each area spans
1.6 x 0.8 degrees and straddles a UTM zone boundary.

| Region | Area of interest (lon/lat) | UTM zones | Years |
|---|---|---|---|
| bavaria (Germany) | 11.0, 47.7, 12.6, 48.5 | 32/33 N | 2019, 2022, 2024 (2024 = `eo_snapshot.json`) |
| central_valley (California, United States) | -120.8, 36.6, -119.2, 37.4 | 10/11 N | 2019, 2022, 2024 |
| kenya_equator (Kenya) | 35.2, -0.4, 36.8, 0.4 | 36/37, both hemispheres | 2019, 2022, 2024 |
| victoria (Australia) | 143.2, -38.0, 144.8, -37.2 | 54/55 S | 2019, 2022, 2024 |

Landsat items are restricted to the OLI/TIRS missions (identifiers starting LC08 or LC09), as in the original
snapshot; the number dropped is in each file and in the manifest. Files fetched before the geometry type was kept
labelled every footprint Polygon; `fetch_eo_regions.py --manifest-only` restores the type from the coordinate nesting
(one MultiPolygon per 2019 file, a tile split at the antimeridian that the catalogue search returned for every area)
and records the count. The workload builder drops footprints split at the antimeridian, since no area is near it.

`eo_regions/MANIFEST.json` lists, per file, the query (area, interval), retrieval time, item counts by collection and
the SHA-256 digest. Terms are those of section 1.

Source statement: contains modified Copernicus Sentinel data (2019, 2022, 2024) and U.S. Geological Survey Landsat
data (2019, 2022, 2024), metadata only.

## 3. Traceability records: `eo_traces/`

`eo_traces/<region>_<year>.json.gz` holds records of the Copernicus Data Space Ecosystem Traceability Service
(https://trace.dataspace.copernicus.eu/api/v1, described at https://dataspace.copernicus.eu/analyse/traceability),
written by `../scripts/fetch_trace_evidence.py` on 2026-12-24 with read-only GET requests:

- `/traces/obsolete?name_prefix=...` for one seeded random datatake per sensing month and every datatake with a
  repeated tile key, both levels. In-region records are kept: provider-issued OBSOLETE events with the reason code.
- `/traces/name/<product>.SAFE.zip` for a seeded sample of catalogue products (all with repeated tile keys, at
  most 80, plus 30 L1C and 30 L2A others) and for the in-region obsolete products (at most 150).

Kept fields: product name, hash and size, input component names (tile granule and datastrip), the number of listed
file contents, event (CREATE, COPY, DELETE, OBSOLETE), obsolescence reason, timestamp and hash algorithm.
Signatures, certificates, per-file content lists and the registering account are dropped.

Terms: the records describe Copernicus Sentinel products, and Regulation (EU) No 1159/2013 defines the data's
metadata as part of the data given free, full and open access (Art. 2(c), 2(d) and 3). The portal terms
(https://dataspace.copernicus.eu/terms-and-conditions) govern other web content. `eo_traces/MANIFEST.json` lists the
SHA-256 digest, retrieval time and request count of every file.

## 4. Raster windows for the executed workflow: `raster_inputs/`

Twelve GeoTIFF windows copied, without resampling, from the public Earth Search (Element 84) Sentinel-2 Level-2A
Cloud-Optimized GeoTIFF archive (https://sentinel-cogs.s3.us-west-2.amazonaws.com/sentinel-s2-l2a-cogs/, collection
`sentinel-2-l2a`; each STAC item JSON is stored beside its images), written by `../scripts/fetch_raster_inputs.py` with
anonymous read-only HTTPS requests on 2026-12-30 (UTC).

| Tile (UTM zone) | Sensing | Baselines (item suffix, processed) | Bands |
|---|---|---|---|
| 32UQU (32 N) | 2021-07-22 | 03.01 (`_0`, 2021-07-22), 05.00 (`_1`, 2023-01-23) | B04, B08 (10 m), SCL (20 m) |
| 33UUP (33 N) | 2021-07-22 | 03.01 (`_0`, 2021-07-22), 05.00 (`_1`, 2023-01-23) | B04, B08 (10 m), SCL (20 m) |

Area of interest 12.270-12.320 E, 48.200-48.225 N plus a 200 m margin, in each tile's native grid and CRS. The 05.00
items are the provider's 2023 reprocessing of the same sensing, so the pair is a real input change. The 05.00 items
list a reflectance offset of -0.1 and also mark `earthsearch:boa_offset_applied` as true; the pixel values agree with
the 03.01 values (median difference 3 DN in B04), so the offset is already in the data and the workflow does not apply
it again (`raster_workflow.py`; applying it is measured as a sensitivity).

`raster_inputs/MANIFEST.json` lists, per file, the source item and asset URL, the pixel window, shape, data type,
scale and offset, the pixel and file SHA-256 digests, and per item the processing baseline, generation time,
datastrip and datatake identifiers. The workflow refuses an input whose digest differs from the manifest.

Terms: Copernicus Sentinel data are free, full and open under Regulation (EU) No 1159/2013 (section 1). Source
statement: contains modified Copernicus Sentinel data (2021), processed by ESA, retrieved through the Earth Search
catalogue.

## Point-in-time inputs

Upstream catalogues and traceability records change and are reprocessed after retrieval, so these files are
external, point-in-time inputs. Rerunning the fetch scripts changes the results.
