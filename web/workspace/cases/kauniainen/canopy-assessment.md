# Mapped tree canopy in Kauniainen, Finland

**242.20 hectares of mapped tree canopy** covered **40.37%** of the classified municipal area.

This pilot measures the canopy component using the 2024 edition of the HSY land-cover data, derived from 2023 observations, and the 2024 National Land Survey boundary for municipality 235. [Article 20(1)(b)](https://eur-lex.europa.eu/eli/reg/2024/1991/oj/eng#art_20)

| Coverage | Result |
| --- | ---: |
| Municipality | 600.00 ha |
| Classified land and inland water | 600.00 ha |
| Unclassified within the boundary | 0.10 m² |
| Classified share of the municipality | 99.999998% |

## Method and verification

Clip the four HSY mapped tree-height bands and all land-cover classes to the detailed 2024 Kauniainen municipality boundary. Dissolve polygons to count overlapping areas once. Measure the dissolved shapes in ETRS89 / LAEA Europe (EPSG:3035). Divide mapped canopy area by classified area to obtain the canopy share. Divide classified area by total municipal area to obtain coverage, including classified inland water. The canopy percentage uses classified area alone. Geometry validation identified 0 source features for GEOS linework repair before clipping.

QGIS 3.44.16-Solothurn independently clipped and dissolved the original layers. The canopy-area difference was 0.000003 m². Boundary, coverage and canopy areas agreed within the declared 1 m² tolerance. See `qgis-verification.json`.

## Interpretation

The 2024 HSY edition uses 2023 aerial imagery and point clouds. The public basic product clips tree crowns at roads and buildings and maps trees from 2 m in height. The result measures canopy represented by the published classes within classified area. Coverage describes geographic completeness. Local classification accuracy remains unverified. The municipal boundary is a pilot study boundary. The designated Article 14(4) reporting area remains unverified. A change estimate would require a second comparable observation.

## Sources

- Helsinki metropolitan area land cover dataset © HSY and municipalities in the region 2024. Background materials © National Land Survey of Finland 2024 and © Finnish Transport Agency, Digiroad 2024. [Dataset](https://www.hsy.fi/en/environmental-information/open-data/avoin-data---sivut/helsinki-region-land-cover-dataset/) · [Producer methodology](https://avoidatastr.blob.core.windows.net/avoindata/AvoinData/9_Kartat/Maanpeiteaineisto/2024/HSMPA2024-menetelmakuvaus.pdf)
- National Land Survey of Finland, 2024 division into administrative areas, 1:10,000. One municipal polygon was selected and reprojected. [Dataset](https://www.maanmittauslaitos.fi/en/maps-and-spatial-data/datasets-and-interfaces/product-descriptions/division-administrative-areas-vector) · [Archived download](https://www.nic.funet.fi/pub/sci/geo/geodata/mml/hallintorajat_10k/2024/)

The JSON export records the exact input URLs, checksums, WFS feature counts, boundary selection and runtime versions. The repository provides the study boundary as WGS 84 GeoJSON. Data attribution follows [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

## Reproduce locally

From the project checkout, follow **Recompute Kauniainen** in `docs/deployment.md`. It starts with `web/workspace/cases/kauniainen/study-boundary.geojson`, downloads the 14 open HSY layers and repeats the measurement in the local workspace. The same instructions explain how to run the independent QGIS comparison and attach its receipt. In the completed example, open **Export → Evidence brief** to download the archived receipt.
