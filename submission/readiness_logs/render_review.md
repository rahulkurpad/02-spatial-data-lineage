# Rendered-page review

Pages of `paper/paper.pdf` (10 pages) and `paper/supplement.pdf` (9 pages) were rendered to PNG with pypdfium2 at 1.1x to 1.3x and read: main paper pages 6 and 8 at full size (Tables III to VI, the new raster and server tables), the supplement as a 9-page contact sheet and page 4 at full size.

Checked: tables fit their column or page width (the Tectonic log reports no overfull box after `\fittab` wraps Tables III, the reprocessing table and the concurrency table); figure panels and captions do not overlap; the main text ends at the foot of page 8 and References start at the top of page 9; no `??` reference or citation marker appears.

Known layout features, not defects: in the main paper, Tables V and VI float to page 8, after the text that cites them, as IEEEtran top floats do. In the supplement, sections that hold only a float or a figure (for example "Policy figure") show their heading next to the following section's heading, because their float sits at a page top.

Result: no defect found that affects reading or the venue format.
