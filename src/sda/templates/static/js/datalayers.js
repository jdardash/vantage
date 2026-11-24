// Data layers: the paid Google Earth plans' data layers, from free sources.
//
// Population, night lights, human footprint, land cover (10 m world, MODIS,
// US NLCD), forest loss, canopy height, mangroves, croplands, surface water and
// how it changed since 1984, flood history, US flood zones, floods of the last
// two days, land surface temperature, urban heat islands, hillshade, elevation,
// and US census tracts, counties, ZIP codes and congressional districts.
// Trails and topo maps (Waymarked Trails, OpenTopoMap, swisstopo, IGN, USGS)
// and the backcountry layers (PAD-US public land, MVUM, Forest Service roads,
// wilderness, PLSS, fire perimeters now and since records began, avalanche
// danger) were added by task B10.
// Every source was confirmed live and keyless on 2026-11-23: NASA GIBS (WMTS),
// the JRC Global Surface Water and Hansen Global Forest Change tile buckets on
// Google Cloud Storage, Esri's World Hillshade tiles and Impact Observatory land
// cover image service, USGS MRLC's NLCD WMS, FEMA's NFHL and the Census
// Bureau's TIGERweb ArcGIS services. Each one sends CORS headers, which Cesium
// needs for WebGL textures and this module needs to read a pixel.
//
// Every layer is one UrlTemplateImageryProvider added on top of the imagery
// stack (above the basemap and the label overlays), at 70% opacity unless the
// caller says otherwise. A click on the ground with layers on opens one card
// that lists each layer with its date and, where the source allows it, what is
// at that spot: the legend class under the cursor (the tile's pixel matched to
// the nearest legend colour) or the feature from an ArcGIS query (census tract
// name and GEOID, FEMA flood zone).
//
// The catalog below is strict JSON between the two markers so that the server
// (sda/datalayers.py) reads the very same list for the assistant's
// find_layers tool. Keep it JSON: double quotes, no comments, no trailing
// commas.
//
// Interfaces used by other modules:
//   SDADataLayers.CATALOG                 the entries
//   SDADataLayers.search(query) -> [id]   case-insensitive, name and tags
//   SDADataLayers.setLayer(id, on, opacity = 0.7) -> true, or false for an unknown id
//   SDADataLayers.find(query) -> [{id, name, group, date, region, on}]
//   SDADataLayers.active() -> [{id, name, date, opacity}]
// omnisearch.js lists matching layers as LAYER hits; picking one switches it on.
//
// Entry options beyond a tile template:
//   "bounds": [w, s, e, n]  a national map: tiles only inside the box, and the
//                           row is listed only while the view overlaps it
//   "query": {..., "distance": m}  ArcGIS point query with a buffer, for lines
//   "read": "api", "api": "/api/..."  the server's {text} for the clicked point
//   "kind": "vector"        drawn by a registered driver (static/js/backcountry.js
//                           calls SDADataLayers.registerKind('vector', driver))
//
// The choice is kept in localStorage under 'sda.datalayers.v1'.
//
// Page wiring: listed in EXTENSIONS with the mount div 'ext-datalayers'.

(function (global) {
  'use strict';

  var STORE_KEY = 'sda.datalayers.v1';
  var STYLE_ID = 'sda-datalayers-style';
  var DEFAULT_OPACITY = 0.7;
  var HALF = 20037508.342789244;
  var MAX_LAT = 85.0511287798;
  var READ_LEVEL = 13;
  var ERRORS_BEFORE_NOTE = 6;
  var GIBS_DOMAINS = 'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/1.0.0/';

  /* CATALOG-JSON-BEGIN */
  var CATALOG = [
    {
      "id": "population_density",
      "name": "Population density",
      "group": "People",
      "region": "World",
      "tags": ["population", "people", "density", "inhabitants", "demographics", "census", "gpw", "residents"],
      "kind": "gibs",
      "layer": "GPW_Population_Density_2020",
      "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/GPW_Population_Density_2020/default/default/GoogleMapsCompatible_Level7/{z}/{y}/{x}.png",
      "maxLevel": 7,
      "legendType": "scale",
      "legend": [["#fff2d1", "under 1 person per sq km"], ["#ffdaa6", "5 per sq km"], ["#fab151", "25 per sq km"], ["#f76930", "250 per sq km"], ["#f03b20", "500 per sq km"], ["#bd0026", "1,000 or more per sq km"]],
      "read": "pixel",
      "credit": "NASA SEDAC, CIESIN Columbia University (GPWv4), via NASA GIBS",
      "date": "2020",
      "about": "People per square kilometre on a 1 km grid, from national censuses."
    },
    {
      "id": "night_lights",
      "name": "Night lights (Black Marble)",
      "group": "People",
      "region": "World",
      "tags": ["night", "lights", "city lights", "electricity", "urban", "black marble", "viirs", "people", "development"],
      "kind": "gibs",
      "layer": "VIIRS_Black_Marble",
      "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/VIIRS_Black_Marble/default/default/GoogleMapsCompatible_Level8/{z}/{y}/{x}.png",
      "maxLevel": 8,
      "legendType": "scale",
      "legend": [["#04050f", "dark"], ["#25223f", "dim"], ["#8c7a5a", "lit"], ["#f6e3a1", "bright: cities, roads, industry, gas flares"]],
      "read": "pixel",
      "credit": "NASA Black Marble (VIIRS, Suomi NPP), via NASA GIBS",
      "date": "2016",
      "about": "A cloud-free composite of the Earth at night for the whole year."
    },
    {
      "id": "human_footprint",
      "name": "Human footprint",
      "group": "People",
      "region": "World",
      "tags": ["human footprint", "impact", "wilderness", "wild", "development", "people", "pressure"],
      "kind": "gibs",
      "layer": "Human_Footprint_1995-2004",
      "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/Human_Footprint_1995-2004/default/default/GoogleMapsCompatible_Level7/{z}/{y}/{x}.png",
      "maxLevel": 7,
      "legendType": "scale",
      "legend": [["#38a800", "0, wildest"], ["#ffff00", "20"], ["#ffbebe", "40"], ["#ff0000", "60"], ["#a80084", "80"], ["#040003", "100, most altered"]],
      "read": "pixel",
      "credit": "WCS and CIESIN Columbia University, Last of the Wild v2 (NASA SEDAC), via NASA GIBS",
      "date": "1995 to 2004",
      "about": "How much people have altered the land: settlement, roads, farming, lights."
    },
    {
      "id": "urban_expansion_2030",
      "name": "Urban expansion by 2030",
      "group": "People",
      "region": "World",
      "tags": ["urban", "cities", "growth", "expansion", "sprawl", "future", "forecast", "people"],
      "kind": "gibs",
      "layer": "Probabilities_of_Urban_Expansion_2000-2030",
      "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/Probabilities_of_Urban_Expansion_2000-2030/default/default/GoogleMapsCompatible_Level7/{z}/{y}/{x}.png",
      "maxLevel": 7,
      "legendType": "scale",
      "legend": [["#00a8ff", "already urban in 2000"], ["#f9f3d8", "0% chance of becoming urban"], ["#ffd500", "10%"], ["#ff7a00", "25%"], ["#d44928", "50%"], ["#7f2f51", "75%"], ["#00144a", "100%"]],
      "read": "pixel",
      "credit": "Seto, Guneralp and Hutyra 2012 (NASA SEDAC), via NASA GIBS",
      "date": "2000 to 2030 forecast",
      "about": "The chance that open land becomes urban by 2030."
    },
    {
      "id": "anthropogenic_biomes",
      "name": "Anthropogenic biomes",
      "group": "People",
      "region": "World",
      "tags": ["biomes", "anthromes", "land use", "villages", "rangeland", "cropland", "people", "ecology"],
      "kind": "gibs",
      "layer": "Anthropogenic_Biomes_of_the_World_2001-2006",
      "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/Anthropogenic_Biomes_of_the_World_2001-2006/default/default/GoogleMapsCompatible_Level7/{z}/{y}/{x}.png",
      "maxLevel": 7,
      "legendType": "classes",
      "legend": [["#a80000", "Urban"], ["#ff0000", "Dense settlements"], ["#0070ff", "Rice villages"], ["#00c5ff", "Irrigated villages"], ["#00ffc5", "Cropped pastoral villages"], ["#ff73df", "Pastoral villages"], ["#a900e6", "Rainfed villages"], ["#ff00c5", "Rainfed mosaic villages"], ["#70a800", "Residential irrigated cropland"], ["#98e600", "Residential rainfed mosaic"], ["#e6e600", "Populated irrigated cropland"], ["#d1ff73", "Populated rainfed cropland"], ["#ffff73", "Remote cropland"], ["#e69800", "Residential rangeland"], ["#ffd37f", "Populated rangeland"], ["#ffebaf", "Remote rangeland"], ["#2ed16f", "Populated forest"], ["#9ed7c2", "Remote forest"], ["#cdffcd", "Wild forest"], ["#ebffeb", "Sparse trees"], ["#e1e1e1", "Barren"]],
      "read": "pixel",
      "credit": "Ellis and Ramankutty, Anthropogenic Biomes v2 (NASA SEDAC), via NASA GIBS",
      "date": "2001 to 2006",
      "about": "The world's ecosystems as people shape them: villages, croplands, rangelands, wild lands."
    },
    {
      "id": "low_coastal_zone",
      "name": "Low elevation coastal zone",
      "group": "Water and flood",
      "region": "World",
      "tags": ["coast", "coastal", "sea level", "sea level rise", "low lying", "flood", "storm surge", "lecz"],
      "kind": "gibs",
      "layer": "LECZ_Urban_Rural_Extents_Below_10m",
      "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/LECZ_Urban_Rural_Extents_Below_10m/default/default/GoogleMapsCompatible_Level7/{z}/{y}/{x}.png",
      "maxLevel": 7,
      "legendType": "classes",
      "legend": [["#ff9999", "Rural land under 10 m above sea level"], ["#990000", "Urban land under 10 m above sea level"]],
      "read": "pixel",
      "empty": "Not in the low coastal zone",
      "credit": "CIESIN Columbia University, Low Elevation Coastal Zone v2 (NASA SEDAC), via NASA GIBS",
      "date": "2000s",
      "about": "Land within 10 m of sea level that touches the coast, split into urban and rural."
    },
    {
      "id": "land_cover",
      "name": "Land cover, 10 m",
      "group": "Land and forest",
      "region": "World",
      "tags": ["land cover", "land use", "landcover", "trees", "forest", "crops", "built", "buildings", "rangeland", "water", "sentinel-2", "worldcover"],
      "kind": "xyz",
      "url": "https://ic.imagery1.arcgis.com/arcgis/rest/services/Sentinel2_10m_LandCover/ImageServer/exportImage?bbox={westProjected},{southProjected},{eastProjected},{northProjected}&bboxSR=3857&imageSR=3857&size=256,256&format=png32&time=1735689600000,1767225599000&f=image",
      "maxLevel": 16,
      "legendType": "classes",
      "legend": [["#1a5bab", "Water"], ["#358221", "Trees"], ["#87d19e", "Flooded vegetation"], ["#ffdb5c", "Crops"], ["#ed022a", "Built area"], ["#ede9e4", "Bare ground"], ["#f2faff", "Snow and ice"], ["#c8c8c8", "Clouds"], ["#efcfa8", "Rangeland"]],
      "read": "pixel",
      "credit": "Impact Observatory, Microsoft and Esri, Sentinel-2 10 m Land Use/Land Cover (CC BY 4.0)",
      "date": "2025",
      "about": "Nine land classes at 10 m from a year of Sentinel-2 imagery."
    },
    {
      "id": "land_cover_modis",
      "name": "Land cover type (MODIS)",
      "group": "Land and forest",
      "region": "World",
      "tags": ["land cover", "igbp", "modis", "forest", "savanna", "grassland", "wetlands", "cropland", "vegetation"],
      "kind": "gibs",
      "layer": "MODIS_Combined_L3_IGBP_Land_Cover_Type_Annual",
      "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/MODIS_Combined_L3_IGBP_Land_Cover_Type_Annual/default/default/GoogleMapsCompatible_Level8/{z}/{y}/{x}.png",
      "maxLevel": 8,
      "timed": true,
      "legendType": "classes",
      "legend": [["#218a21", "Evergreen needleleaf forest"], ["#31cc31", "Evergreen broadleaf forest"], ["#98cc31", "Deciduous needleleaf forest"], ["#96fa96", "Deciduous broadleaf forest"], ["#8dba8d", "Mixed forest"], ["#ba8d8d", "Closed shrubland"], ["#f5deb3", "Open shrubland"], ["#daeb9d", "Woody savanna"], ["#ffd500", "Savanna"], ["#f0b967", "Grassland"], ["#4783b5", "Permanent wetland"], ["#faef73", "Cropland"], ["#ff0000", "Urban and built-up"], ["#999356", "Cropland and natural vegetation mosaic"], ["#ffffff", "Permanent snow and ice"], ["#bfbfbd", "Barren"], ["#86cae3", "Water"]],
      "read": "pixel",
      "credit": "NASA MODIS MCD12Q1 (Terra and Aqua), via NASA GIBS",
      "date": "2024",
      "about": "Seventeen IGBP classes at 500 m, one map a year since 2001."
    },
    {
      "id": "land_cover_us",
      "name": "Land cover, US (NLCD)",
      "group": "Land and forest",
      "region": "United States",
      "tags": ["land cover", "nlcd", "usgs", "developed", "forest", "wetlands", "pasture", "crops", "impervious", "united states", "us"],
      "kind": "wms",
      "url": "https://www.mrlc.gov/geoserver/mrlc_display/wms",
      "layer": "NLCD_2021_Land_Cover_L48",
      "maxLevel": 15,
      "legendType": "classes",
      "legend": [["#466b9f", "Open water"], ["#d1def8", "Perennial ice and snow"], ["#dec5c5", "Developed, open space"], ["#d99282", "Developed, low intensity"], ["#eb0000", "Developed, medium intensity"], ["#ab0000", "Developed, high intensity"], ["#b3ac9f", "Barren land"], ["#68ab5f", "Deciduous forest"], ["#1c5f2c", "Evergreen forest"], ["#b5c58f", "Mixed forest"], ["#ccb879", "Shrub and scrub"], ["#dfdfc2", "Grassland"], ["#dcd939", "Pasture and hay"], ["#ab6c28", "Cultivated crops"], ["#b8d9eb", "Woody wetlands"], ["#6c9fb8", "Emergent herbaceous wetlands"]],
      "read": "pixel",
      "credit": "USGS and the MRLC consortium, National Land Cover Database 2021",
      "date": "2021",
      "about": "Sixteen land classes at 30 m for the lower 48 states."
    },
    {
      "id": "forest_loss",
      "name": "Forest loss since 2001",
      "group": "Land and forest",
      "region": "World",
      "tags": ["forest", "forest loss", "deforestation", "tree cover loss", "logging", "trees", "hansen", "global forest watch", "clearing", "wildfire"],
      "kind": "xyz",
      "url": "https://storage.googleapis.com/earthenginepartners-hansen/tiles/gfc_v1.13/loss_alpha/{z}/{x}/{y}.png",
      "maxLevel": 12,
      "legendType": "classes",
      "legend": [["#ff0000", "Tree cover lost between 2001 and 2025"]],
      "read": "pixel",
      "empty": "No tree cover loss recorded",
      "credit": "Hansen et al. 2013, University of Maryland, Google, USGS and NASA: Global Forest Change 2000-2025 v1.13 (CC BY 4.0)",
      "date": "2001 to 2025",
      "about": "Every 30 m patch of tree cover cleared, burned or cut since 2001."
    },
    {
      "id": "canopy_height",
      "name": "Tree canopy height",
      "group": "Land and forest",
      "region": "World",
      "tags": ["canopy", "canopy height", "tree height", "forest height", "trees", "gedi", "lidar", "vegetation", "forest"],
      "kind": "gibs",
      "layer": "GEDI_ISS_L3_Canopy_Height_Mean_RH100_201904-202303",
      "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/GEDI_ISS_L3_Canopy_Height_Mean_RH100_201904-202303/default/default/GoogleMapsCompatible_Level7/{z}/{y}/{x}.png",
      "maxLevel": 7,
      "legendType": "scale",
      "legend": [["#e1e1e1", "0 m"], ["#e1d2c5", "5 m"], ["#a0c031", "10 m"], ["#529801", "20 m"], ["#217801", "30 m"], ["#005401", "40 m"], ["#001000", "over 45 m"]],
      "read": "pixel",
      "credit": "NASA GEDI L3 gridded canopy height (University of Maryland), via NASA GIBS",
      "date": "2019 to 2023",
      "about": "Mean top-of-canopy height on a 1 km grid from the GEDI lidar on the ISS, between 52 N and 52 S."
    },
    {
      "id": "mangroves",
      "name": "Mangrove forests",
      "group": "Land and forest",
      "region": "World",
      "tags": ["mangrove", "mangroves", "coast", "forest", "wetland", "tropics"],
      "kind": "gibs",
      "layer": "Mangrove_Forest_Distribution_2000",
      "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/Mangrove_Forest_Distribution_2000/default/default/GoogleMapsCompatible_Level7/{z}/{y}/{x}.png",
      "maxLevel": 7,
      "legendType": "classes",
      "legend": [["#00ff00", "Mangrove forest"]],
      "read": "pixel",
      "empty": "No mangroves mapped",
      "credit": "Giri et al. 2011, USGS (NASA SEDAC), via NASA GIBS",
      "date": "2000",
      "about": "Mangrove forests of the world mapped from Landsat."
    },
    {
      "id": "croplands",
      "name": "Croplands",
      "group": "Land and forest",
      "region": "World",
      "tags": ["cropland", "croplands", "farming", "agriculture", "farms", "crops", "fields"],
      "kind": "gibs",
      "layer": "Agricultural_Lands_Croplands_2000",
      "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/Agricultural_Lands_Croplands_2000/default/default/GoogleMapsCompatible_Level7/{z}/{y}/{x}.png",
      "maxLevel": 7,
      "legendType": "scale",
      "legend": [["#fff7e2", "under 10% cropland"], ["#fddcb1", "20%"], ["#f77b28", "50%"], ["#b23c02", "80%"], ["#6b2704", "100%"]],
      "read": "pixel",
      "credit": "Ramankutty et al. 2008, Global Agricultural Lands (NASA SEDAC), via NASA GIBS",
      "date": "2000",
      "about": "Share of each 10 km cell that is farmed."
    },
    {
      "id": "surface_water",
      "name": "Surface water occurrence",
      "group": "Water and flood",
      "region": "World",
      "tags": ["water", "surface water", "lakes", "rivers", "reservoirs", "wetlands", "flood history", "inundation", "jrc", "floodplain"],
      "kind": "xyz",
      "url": "https://storage.googleapis.com/global-surface-water/tiles2021/occurrence/{z}/{x}/{y}.png",
      "maxLevel": 13,
      "legendType": "scale",
      "legend": [["#ffcccc", "water 1% of the time"], ["#cc99f0", "25% of the time"], ["#8066e6", "50% of the time"], ["#4033f2", "75% of the time"], ["#0000ff", "water always"]],
      "read": "pixel",
      "empty": "No surface water seen since 1984",
      "credit": "EC JRC and Google, Global Surface Water 1984-2021 (Pekel et al. 2016, Nature)",
      "date": "1984 to 2021",
      "about": "How often each 30 m pixel was under water in 38 years of Landsat: the flood history of every river and lake."
    },
    {
      "id": "surface_water_seasonality",
      "name": "Surface water seasonality",
      "group": "Water and flood",
      "region": "World",
      "tags": ["water", "surface water", "seasonal", "seasonality", "wet season", "monsoon", "lakes", "rivers", "jrc"],
      "kind": "xyz",
      "url": "https://storage.googleapis.com/global-surface-water/tiles2021/seasonality/{z}/{x}/{y}.png",
      "maxLevel": 13,
      "legendType": "scale",
      "legend": [["#99d9ea", "water 1 month a year"], ["#6690d4", "6 months"], ["#0000aa", "12 months, permanent"]],
      "read": "pixel",
      "empty": "No water in 2021",
      "credit": "EC JRC and Google, Global Surface Water 1984-2021 (Pekel et al. 2016, Nature)",
      "date": "2021",
      "about": "How many months of the year each pixel held water."
    },
    {
      "id": "surface_water_change",
      "name": "Surface water change",
      "group": "Water and flood",
      "region": "World",
      "tags": ["water", "surface water", "change", "new water", "lost water", "drought", "dams", "reservoirs", "jrc", "transitions"],
      "kind": "xyz",
      "url": "https://storage.googleapis.com/global-surface-water/tiles2021/transitions/{z}/{x}/{y}.png",
      "maxLevel": 13,
      "legendType": "classes",
      "legend": [["#0000ff", "Permanent"], ["#22b14c", "New permanent"], ["#d1102d", "Lost permanent"], ["#99d9ea", "Seasonal"], ["#b5e61d", "New seasonal"], ["#e6a1aa", "Lost seasonal"], ["#ff7f27", "Seasonal to permanent"], ["#ffc90e", "Permanent to seasonal"], ["#7f7f7f", "Ephemeral permanent"], ["#c3c3c3", "Ephemeral seasonal"]],
      "read": "pixel",
      "empty": "No surface water",
      "credit": "EC JRC and Google, Global Surface Water 1984-2021 (Pekel et al. 2016, Nature)",
      "date": "1984 vs 2021",
      "about": "Where water appeared, disappeared or changed season between the first and last year."
    },
    {
      "id": "flood_hazard_history",
      "name": "Flood history 1985 to 2003",
      "group": "Water and flood",
      "region": "World",
      "tags": ["flood", "floods", "flood history", "flooding", "hazard", "risk", "disaster", "dartmouth"],
      "kind": "gibs",
      "layer": "NDH_Flood_Hazard_Frequency_Distribution_1985-2003",
      "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/NDH_Flood_Hazard_Frequency_Distribution_1985-2003/default/default/GoogleMapsCompatible_Level7/{z}/{y}/{x}.png",
      "maxLevel": 7,
      "legendType": "scale",
      "legend": [["#f5f6d9", "1 flood"], ["#d7dbeb", "4 floods"], ["#9dbbd9", "8 floods"], ["#74a9cf", "12 floods"], ["#3488bd", "20 floods"], ["#0570b0", "26 or more floods"]],
      "read": "pixel",
      "empty": "No large flood recorded",
      "credit": "CIESIN Columbia University and World Bank, Natural Disaster Hotspots, with Dartmouth Flood Observatory data (NASA SEDAC), via NASA GIBS",
      "date": "1985 to 2003",
      "about": "How many large floods reached each place in 19 years."
    },
    {
      "id": "flood_zones_us",
      "name": "Flood zones, US (FEMA)",
      "group": "Water and flood",
      "region": "United States",
      "tags": ["flood", "flood zone", "floodplain", "fema", "nfhl", "firm", "100 year flood", "insurance", "united states", "us"],
      "kind": "xyz",
      "url": "https://hazards.fema.gov/arcgis/rest/services/public/NFHL/MapServer/export?bbox={westProjected},{southProjected},{eastProjected},{northProjected}&bboxSR=3857&imageSR=3857&size=256,256&format=png32&transparent=true&layers=show:28&f=image",
      "maxLevel": 18,
      "minLevel": 13,
      "legendType": "classes",
      "legend": [["#00e6ff", "1% annual chance (100-year) flood zone"], ["#ff0000", "Regulatory floodway"], ["#ff8000", "0.2% annual chance (500-year) flood zone"], ["#f2e673", "Undetermined flood hazard"]],
      "read": "query",
      "query": {"url": "https://hazards.fema.gov/arcgis/rest/services/public/NFHL/MapServer/28/query", "fields": ["FLD_ZONE", "ZONE_SUBTY"], "format": "Zone {FLD_ZONE}, {ZONE_SUBTY}", "none": "Outside any mapped flood zone"},
      "credit": "FEMA National Flood Hazard Layer (public domain)",
      "date": "current effective maps",
      "about": "The flood insurance rate map zones: the 100-year and 500-year floodplains and floodways."
    },
    {
      "id": "floods_now",
      "name": "Floods in the last two days",
      "group": "Water and flood",
      "region": "World",
      "tags": ["flood", "floods", "flooding", "now", "current", "today", "near real time", "modis", "disaster"],
      "kind": "gibs",
      "layer": "MODIS_Combined_Flood_2-Day",
      "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/MODIS_Combined_Flood_2-Day/default/default/GoogleMapsCompatible_Level9/{z}/{y}/{x}.png",
      "maxLevel": 9,
      "timed": true,
      "legendType": "classes",
      "legend": [["#32d2f5", "Normal surface water"], ["#ffff00", "Recurring flood"], ["#fa1e24", "Flood"], ["#afafaf", "Not enough clear views (cloud)"]],
      "read": "pixel",
      "empty": "No water seen",
      "credit": "NASA LANCE MODIS near real-time global flood product (MCDWD), via NASA GIBS",
      "date": "latest two days",
      "about": "Water seen by MODIS over two days, with water outside its normal extent marked as flood."
    },
    {
      "id": "land_surface_temperature",
      "name": "Land surface temperature, day",
      "group": "Heat",
      "region": "World",
      "tags": ["heat", "temperature", "land surface temperature", "lst", "hot", "thermal", "modis", "climate", "surface"],
      "kind": "gibs",
      "layer": "MODIS_Terra_L3_Land_Surface_Temp_Monthly_Day",
      "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/MODIS_Terra_L3_Land_Surface_Temp_Monthly_Day/default/default/GoogleMapsCompatible_Level6/{z}/{y}/{x}.png",
      "maxLevel": 6,
      "timed": true,
      "legendType": "scale",
      "legend": [["#c900ff", "-73 C or colder"], ["#000aff", "-43 C"], ["#0bffe6", "-13 C"], ["#66ff12", "2 C"], ["#c5ff00", "17 C"], ["#ffe500", "32 C"], ["#ff9700", "47 C"], ["#ff0100", "77 C or hotter"]],
      "read": "pixel",
      "empty": "No clear-sky reading this month",
      "credit": "NASA MODIS Terra MOD11C3 land surface temperature, via NASA GIBS",
      "date": "latest month",
      "about": "How hot the ground itself gets by day, as a monthly mean."
    },
    {
      "id": "urban_heat_island",
      "name": "Urban heat islands",
      "group": "Heat",
      "region": "World",
      "tags": ["heat", "urban heat island", "uhi", "cities", "temperature", "hot", "summer", "climate"],
      "kind": "gibs",
      "layer": "UHI_Urban-Rural_Summer_Day_Max_Land_Surface_Temp_Difference_2013",
      "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/UHI_Urban-Rural_Summer_Day_Max_Land_Surface_Temp_Difference_2013/default/default/GoogleMapsCompatible_Level7/{z}/{y}/{x}.png",
      "maxLevel": 7,
      "legendType": "classes",
      "legend": [["#022682", "over 3 C cooler than the countryside"], ["#2f55b5", "2 to 3 C cooler"], ["#2699bf", "1 to 2 C cooler"], ["#79def2", "0.25 to 1 C cooler"], ["#c7d79e", "about the same"], ["#f4e492", "0.25 to 1 C warmer"], ["#f4b070", "1 to 2 C warmer"], ["#d15f32", "2 to 3 C warmer"], ["#aa1005", "over 3 C warmer than the countryside"]],
      "read": "pixel",
      "empty": "Not an urban area in this dataset",
      "credit": "CIESIN Columbia University, Global Urban Heat Island v1 (NASA SEDAC), via NASA GIBS",
      "date": "summer 2013",
      "about": "How much hotter each city's ground is than the land around it on summer days."
    },
    {
      "id": "hillshade",
      "name": "Hillshade",
      "group": "Terrain",
      "region": "World",
      "tags": ["hillshade", "relief", "terrain", "mountains", "shaded relief", "topography", "slopes", "elevation"],
      "kind": "xyz",
      "url": "https://server.arcgisonline.com/ArcGIS/rest/services/Elevation/World_Hillshade/MapServer/tile/{z}/{y}/{x}",
      "maxLevel": 16,
      "legendType": "scale",
      "legend": [["#ffffff", "slope facing the light"], ["#bfbfbf", "flat ground"], ["#4d4d4d", "slope in shadow"]],
      "credit": "Esri World Hillshade. Sources: Esri, Vantor, Airbus DS, USGS, NGA, NASA, CGIAR, N Robinson, NCEAS, NLS, OS, NMA, Geodatastyrelsen, Rijkswaterstaat, GSA, Geoland, FEMA, Intermap, and the GIS user community",
      "date": "current",
      "about": "The land lit from the north-west so every ridge and valley stands out."
    },
    {
      "id": "elevation",
      "name": "Elevation colours",
      "group": "Terrain",
      "region": "World",
      "tags": ["elevation", "height", "altitude", "dem", "srtm", "topography", "terrain", "mountains"],
      "kind": "gibs",
      "layer": "SRTM_Color_Index",
      "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/SRTM_Color_Index/default/default/GoogleMapsCompatible_Level12/{z}/{y}/{x}.png",
      "maxLevel": 12,
      "legendType": "scale",
      "legend": [["#007527", "5 m"], ["#00a245", "200 m"], ["#76cd24", "600 m"], ["#c4d60b", "1,000 m"], ["#cda30e", "2,000 m"], ["#ae5b2c", "3,000 m"], ["#b8b5b5", "5,000 m"], ["#ffffff", "over 8,400 m"]],
      "read": "pixel",
      "credit": "NASA and NGA Shuttle Radar Topography Mission, via NASA GIBS",
      "date": "February 2000",
      "about": "Height above sea level on a 30 m grid between 60 N and 56 S."
    },
    {
      "id": "trails_hiking",
      "name": "Hiking trails (Waymarked Trails)",
      "group": "Trails and topo maps",
      "region": "World",
      "tags": ["trails", "hiking", "walking", "footpaths", "long distance", "routes", "waymarked", "backcountry", "outdoors", "gaia", "peakvisor"],
      "kind": "xyz",
      "url": "https://tile.waymarkedtrails.org/hiking/{z}/{x}/{y}.png",
      "maxLevel": 18,
      "legendType": "classes",
      "legend": [["#b20303", "International route"], ["#152eec", "National route"], ["#ffa304", "Regional route"], ["#7d31c6", "Local route"]],
      "read": "api",
      "api": "/api/backcountry/trails?kind=hiking",
      "credit": "Waymarked Trails (Sarah Hoffmann), map data OpenStreetMap contributors (ODbL), tiles CC BY-SA 3.0",
      "date": "updated daily from OpenStreetMap",
      "about": "Every signed hiking route in OpenStreetMap, coloured by network. Click a line for the route names."
    },
    {
      "id": "trails_cycling",
      "name": "Cycling routes (Waymarked Trails)",
      "group": "Trails and topo maps",
      "region": "World",
      "tags": ["trails", "cycling", "bike", "bicycle", "routes", "eurovelo", "waymarked", "outdoors"],
      "kind": "xyz",
      "url": "https://tile.waymarkedtrails.org/cycling/{z}/{x}/{y}.png",
      "maxLevel": 18,
      "legendType": "classes",
      "legend": [["#b20303", "International route"], ["#152eec", "National route"], ["#ffa304", "Regional route"], ["#7d31c6", "Local route"]],
      "read": "api",
      "api": "/api/backcountry/trails?kind=cycling",
      "credit": "Waymarked Trails (Sarah Hoffmann), map data OpenStreetMap contributors (ODbL), tiles CC BY-SA 3.0",
      "date": "updated daily from OpenStreetMap",
      "about": "Signed cycle routes from EuroVelo down to local loops."
    },
    {
      "id": "trails_mtb",
      "name": "Mountain bike trails (Waymarked Trails)",
      "group": "Trails and topo maps",
      "region": "World",
      "tags": ["trails", "mountain bike", "mtb", "singletrack", "bike", "routes", "waymarked", "outdoors", "trailforks"],
      "kind": "xyz",
      "url": "https://tile.waymarkedtrails.org/mtb/{z}/{x}/{y}.png",
      "maxLevel": 18,
      "legendType": "classes",
      "legend": [["#b20303", "International route"], ["#152eec", "National route"], ["#ffa304", "Regional route"], ["#7d31c6", "Local route"]],
      "read": "api",
      "api": "/api/backcountry/trails?kind=mtb",
      "credit": "Waymarked Trails (Sarah Hoffmann), map data OpenStreetMap contributors (ODbL), tiles CC BY-SA 3.0",
      "date": "updated daily from OpenStreetMap",
      "about": "Signed mountain bike routes."
    },
    {
      "id": "ski_slopes",
      "name": "Ski pistes and winter routes",
      "group": "Trails and topo maps",
      "region": "World",
      "tags": ["ski", "skiing", "pistes", "slopes", "winter", "snow", "nordic", "cross country", "snowshoe", "waymarked", "fatmap"],
      "kind": "xyz",
      "url": "https://tile.waymarkedtrails.org/slopes/{z}/{x}/{y}.png",
      "maxLevel": 18,
      "legendType": "classes",
      "legend": [["#007029", "Novice piste"], ["#152eec", "Easy piste"], ["#b20303", "Intermediate piste"], ["#000000", "Advanced, expert or extreme piste"], ["#ffa304", "Freeride route"], ["#db00db", "Nordic (cross-country) trail"], ["#00dbdb", "Winter hiking or snowshoe route"], ["#8400aa", "Sled or sleigh run"]],
      "read": "api",
      "api": "/api/backcountry/trails?kind=slopes",
      "credit": "Waymarked Trails (Sarah Hoffmann), map data OpenStreetMap contributors (ODbL), tiles CC BY-SA 3.0",
      "date": "updated daily from OpenStreetMap",
      "about": "Downhill pistes, nordic loops and winter routes: the winter map."
    },
    {
      "id": "topo_opentopomap",
      "name": "OpenTopoMap",
      "group": "Trails and topo maps",
      "region": "World",
      "tags": ["topo", "topographic", "contours", "contour lines", "map", "relief", "hiking map", "opentopomap", "outdoors"],
      "kind": "xyz",
      "url": "https://a.tile.opentopomap.org/{z}/{x}/{y}.png",
      "maxLevel": 17,
      "legendType": "classes",
      "legend": [["#b28f64", "Contour line"], ["#a6d18f", "Forest"], ["#9ccbf2", "Water"], ["#e3343f", "Main road"], ["#000000", "Path or track"]],
      "credit": "OpenTopoMap (CC BY-SA 3.0), map data OpenStreetMap contributors (ODbL), SRTM elevation",
      "date": "rendered from OpenStreetMap",
      "about": "A topographic map of the world with contours and hill shading. A volunteer server: light use only."
    },
    {
      "id": "topo_swisstopo",
      "name": "Swiss national map (swisstopo)",
      "group": "Trails and topo maps",
      "region": "Switzerland",
      "tags": ["topo", "topographic", "national map", "swisstopo", "switzerland", "swiss", "landeskarte", "alps", "contours"],
      "kind": "xyz",
      "url": "https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.pixelkarte-farbe/default/current/3857/{z}/{x}/{y}.jpeg",
      "maxLevel": 18,
      "bounds": [5.9, 45.8, 10.5, 47.85],
      "legendType": "classes",
      "legend": [["#c98d4a", "Contour line"], ["#9fcf8b", "Forest"], ["#7fbfe6", "Water"], ["#e0503c", "Main road"], ["#000000", "Path"]],
      "credit": "Federal Office of Topography swisstopo, national map (free geodata, OGD terms)",
      "date": "current edition",
      "about": "Switzerland's national map series, the 1:25,000 sheets at the closest zoom."
    },
    {
      "id": "topo_ign_france",
      "name": "IGN Plan v2, France",
      "group": "Trails and topo maps",
      "region": "France",
      "tags": ["topo", "topographic", "national map", "ign", "france", "french", "geoportail", "plan ign", "pyrenees", "alps"],
      "kind": "xyz",
      "url": "https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2&STYLE=normal&TILEMATRIXSET=PM&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&FORMAT=image/png",
      "maxLevel": 18,
      "bounds": [-5.3, 41.3, 9.7, 51.15],
      "legendType": "classes",
      "legend": [["#f5e7c8", "Built-up area"], ["#cfe5b7", "Forest"], ["#a7d2f0", "Water"], ["#f2a35e", "Main road"], ["#8a8a8a", "Path"]],
      "credit": "IGN France, Geoplateforme, Plan IGN v2 (Etalab Open Licence 2.0)",
      "date": "current",
      "about": "France's national reference map from IGN, metropolitan France and Corsica."
    },
    {
      "id": "topo_usgs",
      "name": "USGS Topo, US",
      "group": "Trails and topo maps",
      "region": "United States",
      "tags": ["topo", "topographic", "national map", "usgs", "quad", "contours", "united states", "us"],
      "kind": "xyz",
      "url": "https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer/tile/{z}/{y}/{x}",
      "maxLevel": 16,
      "bounds": [-179.5, 18.5, -66.5, 71.5],
      "legendType": "classes",
      "legend": [["#c8a27a", "Contour line"], ["#cde6c0", "Forest or woodland"], ["#a6cee8", "Water"], ["#e05a47", "Main road"], ["#6e6e6e", "Trail or minor road"]],
      "credit": "USGS The National Map, US Topo (public domain)",
      "date": "current",
      "about": "The USGS national topographic map with contours, trails and place names."
    },
    {
      "id": "public_land_us",
      "name": "Public land, US (PAD-US)",
      "group": "Backcountry",
      "region": "United States",
      "tags": ["public land", "land ownership", "private land", "blm", "forest service", "national forest", "national park", "state land", "wilderness", "padus", "who owns", "hunting", "camping", "gaia"],
      "kind": "vector",
      "api": "/api/backcountry/land",
      "box": true,
      "legendType": "classes",
      "legend": [["#3c9a46", "US Forest Service"], ["#f0c43c", "Bureau of Land Management"], ["#9b6fd0", "National Park Service"], ["#2f8fcf", "US Fish and Wildlife Service"], ["#d0743c", "Other federal (military, reclamation, Corps of Engineers)"], ["#46c1c4", "State land, parks and wildlife areas"], ["#a0c96a", "City, county and regional land"], ["#b0856a", "American Indian lands"], ["#d77fa1", "Private conservation and easements"], ["#9e9e9e", "Joint or unknown manager"]],
      "read": "vector",
      "credit": "USGS Gap Analysis Project, PAD-US 4.1 (public domain)",
      "date": "PAD-US 4.1",
      "about": "Who owns and manages the land: federal, state, local, tribal and conservation land. Unshaded ground is private or unmapped. Click an area for its manager and designation."
    },
    {
      "id": "mvum_roads",
      "name": "Motor vehicle use roads (MVUM), US",
      "group": "Backcountry",
      "region": "United States",
      "tags": ["mvum", "motor vehicle use map", "forest roads", "4x4", "off road", "ohv", "overland", "national forest", "roads", "dispersed camping"],
      "kind": "xyz",
      "url": "https://apps.fs.usda.gov/arcx/rest/services/EDW/EDW_MVUM_01/MapServer/export?bbox={westProjected},{southProjected},{eastProjected},{northProjected}&bboxSR=3857&imageSR=3857&size=256,256&format=png32&transparent=true&layers=show:1&f=image",
      "maxLevel": 18,
      "minLevel": 10,
      "legendType": "classes",
      "legend": [["#000000", "Open to all vehicles, yearlong"], ["#808080", "Highway legal vehicles only, or special designation"], ["#cccccc", "Seasonal (grey halo)"]],
      "read": "query",
      "query": {"url": "https://apps.fs.usda.gov/arcx/rest/services/EDW/EDW_MVUM_01/MapServer/1/query", "fields": ["name", "id", "mvum_symbol_name", "passengervehicle_datesopen"], "format": "{name} (road {id}): {mvum_symbol_name}, open {passengervehicle_datesopen}", "none": "No MVUM road within 60 m", "distance": 60},
      "credit": "USDA Forest Service, Motor Vehicle Use Maps (EDW, public domain)",
      "date": "current",
      "about": "National Forest roads and who may drive them, with seasonal dates. The legal map for driving on Forest Service land."
    },
    {
      "id": "mvum_trails",
      "name": "Motor vehicle use trails (MVUM), US",
      "group": "Backcountry",
      "region": "United States",
      "tags": ["mvum", "motor vehicle use map", "ohv", "atv", "utv", "motorcycle", "dirt bike", "trails", "national forest", "off road"],
      "kind": "xyz",
      "url": "https://apps.fs.usda.gov/arcx/rest/services/EDW/EDW_MVUM_01/MapServer/export?bbox={westProjected},{southProjected},{eastProjected},{northProjected}&bboxSR=3857&imageSR=3857&size=256,256&format=png32&transparent=true&layers=show:2&f=image",
      "maxLevel": 18,
      "minLevel": 10,
      "legendType": "classes",
      "legend": [["#000000", "Open to vehicles 50 in or less, or motorcycles, yearlong"], ["#808080", "Special designation"], ["#cccccc", "Seasonal (grey halo)"]],
      "read": "query",
      "query": {"url": "https://apps.fs.usda.gov/arcx/rest/services/EDW/EDW_MVUM_01/MapServer/2/query", "fields": ["name", "id", "mvum_symbol_name"], "format": "{name} (trail {id}): {mvum_symbol_name}", "none": "No MVUM trail within 60 m", "distance": 60},
      "credit": "USDA Forest Service, Motor Vehicle Use Maps (EDW, public domain)",
      "date": "current",
      "about": "National Forest trails open to ATVs, side by sides and motorcycles."
    },
    {
      "id": "usfs_roads",
      "name": "Forest Service roads, US",
      "group": "Backcountry",
      "region": "United States",
      "tags": ["forest roads", "forest service", "usfs", "gravel roads", "dirt roads", "national forest", "roads", "access"],
      "kind": "xyz",
      "url": "https://apps.fs.usda.gov/arcx/rest/services/EDW/EDW_RoadBasic_01/MapServer/export?bbox={westProjected},{southProjected},{eastProjected},{northProjected}&bboxSR=3857&imageSR=3857&size=256,256&format=png32&transparent=true&layers=show:0,1&f=image",
      "maxLevel": 18,
      "minLevel": 10,
      "legendType": "classes",
      "legend": [["#343434", "Paved, gravel or dirt road for passenger cars"], ["#f2f2f2", "Not maintained for passenger cars"]],
      "read": "query",
      "query": {"url": "https://apps.fs.usda.gov/arcx/rest/services/EDW/EDW_RoadBasic_01/MapServer/0/query", "fields": ["name", "id", "surface_type", "oper_maint_level"], "format": "{name} (FS road {id}), {surface_type}, {oper_maint_level}", "none": "No Forest Service road within 60 m", "distance": 60},
      "credit": "USDA Forest Service, National Forest System Roads (EDW, public domain)",
      "date": "current",
      "about": "Every National Forest System road with its surface and maintenance level."
    },
    {
      "id": "wilderness_us",
      "name": "Wilderness areas, US",
      "group": "Backcountry",
      "region": "United States",
      "tags": ["wilderness", "wilderness areas", "protected", "no bikes", "no motors", "backcountry", "national wilderness"],
      "kind": "xyz",
      "url": "https://apps.fs.usda.gov/arcx/rest/services/EDW/EDW_Wilderness_01/MapServer/export?bbox={westProjected},{southProjected},{eastProjected},{northProjected}&bboxSR=3857&imageSR=3857&size=256,256&format=png32&transparent=true&layers=show:0&f=image",
      "maxLevel": 18,
      "minLevel": 5,
      "legendType": "classes",
      "legend": [["#ffbebe", "Designated wilderness"]],
      "read": "query",
      "query": {"url": "https://apps.fs.usda.gov/arcx/rest/services/EDW/EDW_Wilderness_01/MapServer/0/query", "fields": ["wildernessname", "gis_acres"], "format": "{wildernessname}, {gis_acres} acres", "none": "Outside every designated wilderness"},
      "credit": "USDA Forest Service, National Wilderness Areas (EDW, public domain)",
      "date": "current",
      "about": "The National Wilderness Preservation System on every agency's land: no motors, no bicycles."
    },
    {
      "id": "plss_us",
      "name": "Township and section grid (PLSS), US",
      "group": "Backcountry",
      "region": "United States",
      "tags": ["plss", "township", "range", "section", "survey", "cadastral", "public land survey", "blm", "land grid"],
      "kind": "xyz",
      "url": "https://gis.blm.gov/arcgis/rest/services/Cadastral/BLM_Natl_PLSS_CadNSDI/MapServer/export?bbox={westProjected},{southProjected},{eastProjected},{northProjected}&bboxSR=3857&imageSR=3857&size=256,256&format=png32&transparent=true&layers=show:1,2&f=image",
      "maxLevel": 18,
      "minLevel": 11,
      "legendType": "classes",
      "legend": [["#ff0000", "Township boundary"], ["#ff7f7f", "Section boundary"]],
      "read": "query",
      "query": {"url": "https://gis.blm.gov/arcgis/rest/services/Cadastral/BLM_Natl_PLSS_CadNSDI/MapServer/2/query", "fields": ["FRSTDIVTXT", "FRSTDIVLAB", "PLSSID"], "format": "{FRSTDIVTXT} {FRSTDIVLAB}, township {PLSSID}", "none": "Outside the PLSS survey (the original states and Texas)"},
      "credit": "Bureau of Land Management, PLSS CadNSDI (public domain)",
      "date": "current",
      "about": "The Public Land Survey System grid of townships and one-square-mile sections."
    },
    {
      "id": "fires_current_us",
      "name": "Wildfire perimeters now, US",
      "group": "Backcountry",
      "region": "United States",
      "tags": ["fire", "wildfire", "fires", "perimeter", "burning", "now", "current", "nifc", "smoke", "closure"],
      "kind": "vector",
      "api": "/api/backcountry/fires/current",
      "legendType": "classes",
      "legend": [["#ff3b00", "Fire perimeter this season"]],
      "read": "vector",
      "credit": "NIFC WFIGS interagency fire perimeters, current year (public domain)",
      "date": "every 15 minutes",
      "about": "The mapped edge of every wildfire and prescribed fire reported this season, with containment."
    },
    {
      "id": "fire_history_us",
      "name": "Fire history, US",
      "group": "Backcountry",
      "region": "United States",
      "tags": ["fire", "wildfire", "fire history", "burn scar", "burned", "historical fires", "perimeters", "nifc", "gaia"],
      "kind": "vector",
      "api": "/api/backcountry/fires/history",
      "box": true,
      "years": true,
      "legendType": "classes",
      "legend": [["#ff2a1a", "this year or last"], ["#ff7a1a", "2 to 5 years ago"], ["#ffc21a", "6 to 10 years ago"], ["#b5651d", "11 to 20 years ago"], ["#6d4c41", "more than 20 years ago"]],
      "read": "vector",
      "credit": "NIFC Interagency Fire Perimeter History, all years (public domain)",
      "date": "all years on record",
      "about": "Where fires have burned, coloured by how long ago. Old burns mean dead trees, open views and fresh growth."
    },
    {
      "id": "avalanche_us",
      "name": "Avalanche danger, US",
      "group": "Backcountry",
      "region": "United States",
      "tags": ["avalanche", "avalanche danger", "avalanche forecast", "snow", "ski touring", "backcountry skiing", "winter", "danger"],
      "kind": "vector",
      "api": "/api/backcountry/avalanche",
      "legendType": "classes",
      "legend": [["#50b848", "1 Low"], ["#fff200", "2 Moderate"], ["#f7941e", "3 Considerable"], ["#ed1c24", "4 High"], ["#231f20", "5 Extreme"], ["#8c8c8c", "No rating (off season or not issued)"]],
      "read": "vector",
      "credit": "avalanche.org (American Avalanche Association) and the US avalanche centres",
      "date": "today's forecasts",
      "about": "Every US avalanche forecast zone coloured by today's danger. Click a zone for the travel advice and the link to its centre's forecast."
    },
    {
      "id": "census_tracts",
      "name": "Census tracts, US",
      "group": "US boundaries",
      "region": "United States",
      "tags": ["census", "census tracts", "tracts", "geoid", "demographics", "boundaries", "united states", "us", "tiger"],
      "kind": "xyz",
      "url": "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Tracts_Blocks/MapServer/export?bbox={westProjected},{southProjected},{eastProjected},{northProjected}&bboxSR=3857&imageSR=3857&size=256,256&format=png32&transparent=true&layers=show:0&f=image",
      "maxLevel": 18,
      "minLevel": 9,
      "legendType": "classes",
      "legend": [["#26716f", "Census tract boundary"]],
      "read": "query",
      "query": {"url": "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Tracts_Blocks/MapServer/0/query", "fields": ["NAME", "GEOID"], "format": "{NAME} (GEOID {GEOID})", "none": "Outside any US census tract"},
      "credit": "US Census Bureau TIGERweb (public domain)",
      "date": "2026 boundaries",
      "about": "The small areas the Census Bureau reports statistics for, about 4,000 people each."
    },
    {
      "id": "counties_us",
      "name": "Counties, US",
      "group": "US boundaries",
      "region": "United States",
      "tags": ["counties", "county", "boundaries", "census", "united states", "us", "tiger", "fips"],
      "kind": "xyz",
      "url": "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/State_County/MapServer/export?bbox={westProjected},{southProjected},{eastProjected},{northProjected}&bboxSR=3857&imageSR=3857&size=256,256&format=png32&transparent=true&layers=show:1,3,5,7,9,11,13&f=image",
      "maxLevel": 18,
      "minLevel": 4,
      "legendType": "classes",
      "legend": [["#b4b4b4", "County boundary"]],
      "read": "query",
      "query": {"url": "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/State_County/MapServer/1/query", "fields": ["NAME", "GEOID"], "format": "{NAME} (FIPS {GEOID})", "none": "Outside any US county"},
      "credit": "US Census Bureau TIGERweb (public domain)",
      "date": "2026 boundaries",
      "about": "County and county-equivalent boundaries."
    },
    {
      "id": "zip_codes_us",
      "name": "ZIP code areas, US",
      "group": "US boundaries",
      "region": "United States",
      "tags": ["zip", "zip code", "postal code", "zcta", "boundaries", "census", "united states", "us", "tiger"],
      "kind": "xyz",
      "url": "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/PUMA_TAD_TAZ_UGA_ZCTA/MapServer/export?bbox={westProjected},{southProjected},{eastProjected},{northProjected}&bboxSR=3857&imageSR=3857&size=256,256&format=png32&transparent=true&layers=show:1&f=image",
      "maxLevel": 18,
      "minLevel": 8,
      "legendType": "classes",
      "legend": [["#9b7fbf", "ZIP Code Tabulation Area boundary"]],
      "read": "query",
      "query": {"url": "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/PUMA_TAD_TAZ_UGA_ZCTA/MapServer/1/query", "fields": ["NAME", "GEOID"], "format": "{NAME}", "none": "Outside any ZIP code area"},
      "credit": "US Census Bureau TIGERweb (public domain)",
      "date": "2020 Census",
      "about": "The Census Bureau's areas that follow five-digit ZIP codes."
    },
    {
      "id": "congressional_districts",
      "name": "Congressional districts, US",
      "group": "US boundaries",
      "region": "United States",
      "tags": ["congress", "congressional districts", "districts", "election", "house", "representatives", "boundaries", "united states", "us", "tiger"],
      "kind": "xyz",
      "url": "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer/export?bbox={westProjected},{southProjected},{eastProjected},{northProjected}&bboxSR=3857&imageSR=3857&size=256,256&format=png32&transparent=true&layers=show:0&f=image",
      "maxLevel": 18,
      "minLevel": 4,
      "legendType": "classes",
      "legend": [["#c47a3a", "Congressional district boundary"]],
      "read": "query",
      "query": {"url": "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer/0/query", "fields": ["NAME", "GEOID"], "format": "{NAME} (GEOID {GEOID})", "none": "Outside any congressional district"},
      "credit": "US Census Bureau TIGERweb (public domain)",
      "date": "120th Congress",
      "about": "The districts that elect the US House of Representatives."
    }
  ];
  /* CATALOG-JSON-END */

  var GROUPS = ['People', 'Land and forest', 'Water and flood', 'Heat', 'Terrain',
    'Trails and topo maps', 'Backcountry', 'US boundaries'];
  var REGION_BADGE = { 'United States': 'US', 'Switzerland': 'CH', 'France': 'FR' };
  var DRIVERS = {};
  var BY_ID = {};
  CATALOG.forEach(function (e) { BY_ID[e.id] = e; });

  function own(obj, key) { return Object.prototype.hasOwnProperty.call(obj, key); }
  function isNum(x) { return typeof x === 'number' && isFinite(x); }
  function entry(id) { return (typeof id === 'string' && own(BY_ID, id)) ? BY_ID[id] : null; }

  // ---------------------------------------------------------------------
  // Search: the same rules as sda/datalayers.py (and omnisearch's fold).
  // ---------------------------------------------------------------------

  function fold(text) {
    if (typeof text !== 'string') return '';
    var s = text;
    try { s = s.normalize('NFKD').replace(/[̀-ͯ]/g, ''); } catch (e) { /* old engine */ }
    return s.toLowerCase().replace(/[^0-9a-z]+/g, ' ').trim();
  }

  function haystack(e) {
    return ' ' + fold([e.name, e.group, e.region, e.tags.join(' ')].join(' ')) + ' ';
  }

  // 0 the name is the query, 1 starts with it, 2 has it as a word start,
  // 3 has it anywhere, 4 only the tags, group or region match.
  function nameTier(e, q) {
    var n = fold(e.name);
    if (n === q) return 0;
    if (n.indexOf(q) === 0) return 1;
    if (n.indexOf(' ' + q) >= 0) return 2;
    if (n.indexOf(q) >= 0) return 3;
    return 4;
  }

  // [{id, tier}] best first; every word of the query must appear somewhere.
  function ranked(query) {
    var q = fold(String(query == null ? '' : query));
    if (!q) return [];
    var words = q.split(' ');
    var hits = [];
    CATALOG.forEach(function (e, i) {
      var hay = haystack(e);
      for (var w = 0; w < words.length; w++) { if (hay.indexOf(words[w]) < 0) return; }
      hits.push({ id: e.id, tier: nameTier(e, q), i: i });
    });
    hits.sort(function (a, b) { return (a.tier - b.tier) || (a.i - b.i); });
    return hits.map(function (h) { return { id: h.id, tier: h.tier }; });
  }

  function search(query) { return ranked(query).map(function (h) { return h.id; }); }

  // ---------------------------------------------------------------------
  // Tile addresses (Web Mercator, the grid Cesium's default tiling uses)
  // ---------------------------------------------------------------------

  function template(e) {
    if (e.kind !== 'wms') return e.url;
    return e.url + '?SERVICE=WMS&VERSION=1.1.1&REQUEST=GetMap&LAYERS=' + encodeURIComponent(e.layer) +
      '&STYLES=&SRS=EPSG:3857&BBOX={westProjected},{southProjected},{eastProjected},{northProjected}' +
      '&WIDTH=256&HEIGHT=256&FORMAT=image/png&TRANSPARENT=true';
  }

  function tileUrl(e, z, x, y) {
    var size = 2 * HALF / Math.pow(2, z);
    var west = -HALF + x * size;
    var north = HALF - y * size;
    var vals = {
      z: z, x: x, y: y, reverseY: Math.pow(2, z) - 1 - y,
      westProjected: west, eastProjected: west + size, northProjected: north, southProjected: north - size
    };
    return template(e).replace(/\{(\w+)\}/g, function (all, key) {
      return own(vals, key) ? String(vals[key]) : all;
    });
  }

  // The tile and the pixel inside it (0..255) that hold lat, lon at level z.
  function tileAt(lat, lon, z) {
    var n = Math.pow(2, z);
    var la = Math.max(-MAX_LAT, Math.min(MAX_LAT, lat)) * Math.PI / 180;
    var xf = (((lon + 180) % 360 + 360) % 360) / 360 * n;
    var yf = (1 - Math.log(Math.tan(la) + 1 / Math.cos(la)) / Math.PI) / 2 * n;
    var x = Math.min(n - 1, Math.floor(xf));
    var y = Math.min(n - 1, Math.max(0, Math.floor(yf)));
    return { z: z, x: x, y: y, px: Math.min(255, Math.floor((xf - x) * 256)),
      py: Math.min(255, Math.max(0, Math.floor((yf - y) * 256))) };
  }

  // ---------------------------------------------------------------------
  // Reading what is at a point
  // ---------------------------------------------------------------------

  function hexRgb(hex) {
    var h = String(hex).replace('#', '');
    return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
  }

  // The legend label for one RGBA pixel, or null when the colour is not in
  // the legend. A transparent pixel is the layer's "empty" sentence.
  function legendFor(e, rgba) {
    if (!rgba || rgba.length < 4) return null;
    if (rgba[3] < 32) return { none: true, text: e.empty || 'Nothing drawn here' };
    var best = null;
    var bestD = Infinity;
    e.legend.forEach(function (row) {
      var c = hexRgb(row[0]);
      var d = Math.sqrt(Math.pow(c[0] - rgba[0], 2) + Math.pow(c[1] - rgba[1], 2) + Math.pow(c[2] - rgba[2], 2));
      if (d < bestD) { bestD = d; best = row[1]; }
    });
    var limit = e.legendType === 'scale' ? 140 : 70;
    if (best === null || bestD > limit) return null;
    return { none: false, text: e.legendType === 'scale' ? 'about ' + best : best };
  }

  function browserPixel(url, px, py) {
    var doc = global.document;
    if (typeof global.fetch !== 'function' || typeof global.createImageBitmap !== 'function' || !doc) {
      return Promise.reject(new Error('this browser cannot read map tiles'));
    }
    return global.fetch(url).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.blob();
    }).then(function (blob) {
      return global.createImageBitmap(blob, { premultiplyAlpha: 'none', colorSpaceConversion: 'none' });
    }).then(function (bmp) {
      var canvas = doc.createElement('canvas');
      canvas.width = bmp.width;
      canvas.height = bmp.height;
      var g = canvas.getContext('2d', { willReadFrequently: true });
      g.drawImage(bmp, 0, 0);
      var sx = Math.min(bmp.width - 1, Math.floor(px * bmp.width / 256));
      var sy = Math.min(bmp.height - 1, Math.floor(py * bmp.height / 256));
      var d = g.getImageData(sx, sy, 1, 1).data;
      if (bmp.close) bmp.close();
      return [d[0], d[1], d[2], d[3]];
    });
  }

  function errText(err) { return String((err && err.message) || err || 'no answer'); }

  function queryUrl(e, lat, lon) {
    var near = isNum(e.query.distance) ? '&distance=' + e.query.distance + '&units=esriSRUnit_Meter' : '';
    return e.query.url + '?geometry=' + lon.toFixed(6) + ',' + lat.toFixed(6) +
      '&geometryType=esriGeometryPoint&inSR=4326&spatialRel=esriSpatialRelIntersects' + near +
      '&outFields=' + e.query.fields.join(',') + '&returnGeometry=false&f=json';
  }

  // -- coverage boxes (national maps) ---------------------------------------

  // The view as {w, s, e, n} in degrees, or null when the camera sees no ground.
  function viewBox() {
    var cam = m.viewer && m.viewer.camera;
    if (!cam || typeof cam.computeViewRectangle !== 'function') return null;
    var r = null;
    try {
      var g = m.viewer.scene && m.viewer.scene.globe;
      r = cam.computeViewRectangle(g ? g.ellipsoid : undefined);
    } catch (err) { r = null; }
    if (!r || !isNum(r.west)) return null;
    var d = 180 / Math.PI;
    return { w: r.west * d, s: r.south * d, e: r.east * d, n: r.north * d };
  }

  // True when the entry has no box, or its box overlaps the view (null: the
  // whole globe, which overlaps everything). A view across the antimeridian
  // (e < w) is taken as two halves.
  function inCoverage(e, view) {
    if (!e || !Array.isArray(e.bounds) || !view) return true;
    var b = e.bounds;
    if (view.n < b[1] || view.s > b[3]) return false;
    var spans = view.e >= view.w ? [[view.w, view.e]] : [[view.w, 180], [-180, view.e]];
    return spans.some(function (x) { return x[1] >= b[0] && x[0] <= b[2]; });
  }

  function formatFeature(e, attrs) {
    return e.query.format.replace(/\{(\w+)\}/g, function (all, key) {
      var v = attrs && own(attrs, key) ? attrs[key] : null;
      return v === null || v === undefined || v === '' ? '?' : String(v);
    }).replace(/, \?$/, '');
  }

  // ---------------------------------------------------------------------
  // The module
  // ---------------------------------------------------------------------

  var m = {
    ctx: null, viewer: null, layers: {}, opacity: {}, dates: {}, errors: {}, notes: {},
    ui: null, handler: null, clickSeq: 0, readPixel: browserPixel, filter: ''
  };

  function note(text) {
    try { if (m.ctx && m.ctx.addIntelItem) m.ctx.addIntelItem(text); } catch (e) { /* feed only */ }
  }

  function clampOpacity(v) {
    var n = Number(v);
    if (v === null || v === '' || !isFinite(n)) return DEFAULT_OPACITY;
    return Math.max(0, Math.min(1, n));
  }

  function load() {
    try {
      var raw = global.localStorage && global.localStorage.getItem(STORE_KEY);
      var j = raw ? JSON.parse(raw) : null;
      if (!j || typeof j.on !== 'object' || j.on === null) return {};
      var out = {};
      Object.keys(j.on).forEach(function (id) { if (entry(id)) out[id] = clampOpacity(j.on[id]); });
      return out;
    } catch (e) { return {}; }
  }

  function save() {
    try {
      var on = {};
      activeIds().forEach(function (id) { on[id] = m.opacity[id]; });
      if (global.localStorage) global.localStorage.setItem(STORE_KEY, JSON.stringify({ on: on }));
    } catch (e) { /* storage blocked: the choice lasts this page only */ }
  }

  function dateOf(e) { return own(m.dates, e.id) ? m.dates[e.id] : (e.date || ''); }

  function hostOf(url) {
    var h = /^https?:\/\/([^/?#]+)/.exec(url);
    return h ? h[1] : url;
  }

  // Tiles that keep failing become one sentence on the layer's row and in the
  // feed, never a silently blank layer.
  function onTileError(e, err) {
    var rec = m.errors[e.id] || (m.errors[e.id] = { count: 0, status: null });
    rec.count += 1;
    var status = err && err.error && err.error.statusCode;
    if (status) rec.status = status;
    if (err) err.retry = false;
    if (rec.count === ERRORS_BEFORE_NOTE) {
      var why = rec.status === 429 ? 'the server says too many requests (429); try again in a few minutes'
        : 'the server did not answer' + (rec.status ? ' (HTTP ' + rec.status + ')' : '');
      m.notes[e.id] = e.name + ': tiles from ' + hostOf(e.url) + ' are not loading, ' + why + '.';
      note(m.notes[e.id]);
      render();
    }
  }

  function makeLayer(e, opacity) {
    var C = global.Cesium;
    var popts = { url: template(e), maximumLevel: e.maxLevel, credit: new C.Credit(e.credit) };
    if (Array.isArray(e.bounds) && C.Rectangle && typeof C.Rectangle.fromDegrees === 'function') {
      popts.rectangle = C.Rectangle.fromDegrees(e.bounds[0], e.bounds[1], e.bounds[2], e.bounds[3]);
    }
    var provider = new C.UrlTemplateImageryProvider(popts);
    if (provider.errorEvent && typeof provider.errorEvent.addEventListener === 'function') {
      provider.errorEvent.addEventListener(function (err) { onTileError(e, err); });
    }
    var opts = { alpha: opacity };
    if (isNum(e.minLevel)) opts.minimumTerrainLevel = e.minLevel;
    var layer = new C.ImageryLayer(provider, opts);
    layer.alpha = opacity;
    // A data layer reads the same by day and by night on a lit globe.
    layer.dayAlpha = 1.0;
    layer.nightAlpha = 1.0;
    layer._sdaData = e.id;
    return layer;
  }

  // The latest date a timed GIBS layer has, from its DescribeDomains answer:
  // "2000-03-01/2026-10-01/P1M" becomes "2026-10 (monthly mean)".
  function domainDate(xml) {
    var all = String(xml || '').match(/<Domain>([^<]+)<\/Domain>/g);
    if (!all) return null;
    var last = all[all.length - 1].replace(/<\/?Domain>/g, '').split(',').pop().trim();
    var parts = last.split('/');
    var end = (parts.length >= 2 ? parts[1] : parts[0]).slice(0, 10);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(end)) return null;
    var period = parts[2] || '';
    if (period === 'P1Y') return end.slice(0, 4);
    if (period === 'P1M') return end.slice(0, 7) + ' (monthly mean)';
    return end;
  }

  function resolveDate(e) {
    if (!e.timed || e.kind !== 'gibs' || typeof global.fetch !== 'function' || own(m.dates, e.id)) {
      return Promise.resolve(dateOf(e));
    }
    var url = GIBS_DOMAINS + e.layer + '/default/GoogleMapsCompatible_Level' + e.maxLevel + '/all/all.xml';
    return global.fetch(url).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.text();
    }).then(function (xml) {
      var d = domainDate(xml);
      if (d) { m.dates[e.id] = d; render(); }
      return dateOf(e);
    }).catch(function () { return dateOf(e); });
  }

  function requestRender() {
    try {
      if (m.viewer && m.viewer.scene && m.viewer.scene.requestRender) m.viewer.scene.requestRender();
    } catch (e) { /* no frame yet */ }
  }

  function setLayer(id, on, opacity) {
    var e = entry(id);
    if (!e) return false;
    var want = on !== false && on !== 0 && on !== 'off';
    var coll = m.viewer && m.viewer.imageryLayers;
    var drv = e.kind === 'vector' ? DRIVERS.vector : null;
    if (e.kind === 'vector' && !drv) return false;
    if (want) {
      var a = opacity === undefined || opacity === null
        ? (own(m.opacity, id) ? m.opacity[id] : DEFAULT_OPACITY) : clampOpacity(opacity);
      m.opacity[id] = a;
      if (drv) {
        if (!m.layers[id]) {
          if (!m.viewer) return false;
          m.layers[id] = drv.add(e, a, m.ctx, render);
          if (!m.layers[id]) return false;
          note('Data layer on: ' + e.name + ' (' + e.credit.split(',')[0] + ')');
        } else {
          drv.setAlpha(m.layers[id], a);
        }
      } else if (!m.layers[id]) {
        if (!coll || !global.Cesium) return false;
        m.layers[id] = makeLayer(e, a);
        // On top of the stack: above the basemap and the label overlays.
        coll.add(m.layers[id]);
        delete m.errors[id];
        delete m.notes[id];
        note('Data layer on: ' + e.name + ' (' + e.credit.split(',')[0] + ')');
        resolveDate(e);
      } else {
        m.layers[id].alpha = a;
      }
    } else if (m.layers[id]) {
      if (drv) drv.remove(m.layers[id]);
      else if (coll && coll.contains(m.layers[id])) coll.remove(m.layers[id], true);
      delete m.layers[id];
      delete m.notes[id];
    }
    syncClicks();
    save();
    render();
    requestRender();
    return true;
  }

  function setOpacity(id, value) {
    if (!entry(id) || !m.layers[id]) return false;
    m.opacity[id] = clampOpacity(value);
    if (BY_ID[id].kind === 'vector' && DRIVERS.vector) DRIVERS.vector.setAlpha(m.layers[id], m.opacity[id]);
    else m.layers[id].alpha = m.opacity[id];
    save();
    requestRender();
    return true;
  }

  function clear() { activeIds().forEach(function (id) { setLayer(id, false); }); }

  // Layers that are on, in stack order, bottom first.
  function activeIds() {
    var ids = Object.keys(m.layers);
    var coll = m.viewer && m.viewer.imageryLayers;
    if (coll && typeof coll.indexOf === 'function') {
      ids.sort(function (a, b) { return coll.indexOf(m.layers[a]) - coll.indexOf(m.layers[b]); });
    }
    return ids;
  }

  function active() {
    return activeIds().map(function (id) {
      var e = BY_ID[id];
      return { id: id, name: e.name, date: dateOf(e), opacity: m.opacity[id] };
    });
  }

  function find(query) {
    return search(query).map(function (id) {
      var e = BY_ID[id];
      return { id: id, name: e.name, group: e.group, date: dateOf(e), region: e.region, on: !!m.layers[id] };
    });
  }

  function publicEntry(id) {
    var e = entry(id);
    return e ? JSON.parse(JSON.stringify(e)) : null;
  }

  // -- the click card -----------------------------------------------------

  function readOne(e, lat, lon) {
    if (e.read === 'vector' && DRIVERS.vector && m.layers[e.id]) {
      return Promise.resolve().then(function () {
        return DRIVERS.vector.read(m.layers[e.id], lat, lon);
      }).catch(function (err) { return 'could not read the layer (' + errText(err) + ')'; });
    }
    if (e.read === 'api' && e.api) {
      if (typeof global.fetch !== 'function') return Promise.resolve(null);
      var base = m.ctx && typeof m.ctx.api === 'string' ? m.ctx.api : '';
      var url = base + e.api + (e.api.indexOf('?') >= 0 ? '&' : '?') +
        'lat=' + lat.toFixed(5) + '&lon=' + lon.toFixed(5);
      return global.fetch(url).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }).then(function (j) {
        return j && j.text ? String(j.text) : 'the server sent no answer';
      }).catch(function (err) { return 'the server did not answer (' + errText(err) + ')'; });
    }
    if (e.read === 'query' && e.query) {
      if (typeof global.fetch !== 'function') return Promise.resolve(null);
      return global.fetch(queryUrl(e, lat, lon)).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }).then(function (j) {
        if (j && j.error) throw new Error(String(j.error.message || 'query refused'));
        var f = j && Array.isArray(j.features) ? j.features[0] : null;
        return f ? formatFeature(e, f.attributes) : e.query.none;
      }).catch(function (err) { return 'the source did not answer (' + errText(err) + ')'; });
    }
    if (e.read === 'pixel') {
      var t = tileAt(lat, lon, Math.min(e.maxLevel, READ_LEVEL));
      return Promise.resolve().then(function () {
        return m.readPixel(tileUrl(e, t.z, t.x, t.y), t.px, t.py);
      }).then(function (rgba) {
        var hit = legendFor(e, rgba);
        return hit ? hit.text : 'a colour outside the legend';
      }).catch(function (err) { return 'could not read the tile (' + errText(err) + ')'; });
    }
    return Promise.resolve(null);
  }

  function fmtLatLon(lat, lon) {
    return Math.abs(lat).toFixed(4) + (lat >= 0 ? ' N, ' : ' S, ') +
      Math.abs(lon).toFixed(4) + (lon >= 0 ? ' E' : ' W');
  }

  function cardFor(lat, lon, values) {
    var ids = activeIds();
    var rows = [['LOCATION', fmtLatLon(lat, lon)]];
    ids.forEach(function (id) {
      var e = BY_ID[id];
      var v = values && own(values, id) ? values[id] : null;
      rows.push([e.name, (v ? v + ' | ' : '') + dateOf(e)]);
    });
    rows.push(['SOURCES', ids.map(function (id) { return BY_ID[id].credit; }).join('; ')]);
    return { name: 'Data layers here', type: 'data layers', rows: rows };
  }

  // Shows the card with what each layer says about the spot. When the reads
  // take longer than SLOW_READ_MS, the names and dates show first so the
  // click is answered at once. Resolves to the final card.
  var SLOW_READ_MS = 350;
  function describeAt(lat, lon) {
    if (!activeIds().length || !isNum(lat) || !isNum(lon)) return Promise.resolve(null);
    var seq = ++m.clickSeq;
    var show = m.ctx && typeof m.ctx.showInfoCard === 'function' ? m.ctx.showInfoCard : null;
    var first = cardFor(lat, lon, null);
    var readable = activeIds().filter(function (id) { return !!BY_ID[id].read; });
    if (!readable.length) {
      if (show) show(first);
      return Promise.resolve(first);
    }
    var done = false;
    var timer = setTimeout(function () {
      if (!done && show && seq === m.clickSeq) show(first);
    }, SLOW_READ_MS);
    return Promise.all(readable.map(function (id) { return readOne(BY_ID[id], lat, lon); })).then(function (vals) {
      done = true;
      clearTimeout(timer);
      var values = {};
      readable.forEach(function (id, i) { if (vals[i]) values[id] = vals[i]; });
      var card = cardFor(lat, lon, values);
      if (show && seq === m.clickSeq) show(card);
      return card;
    });
  }

  function pickLatLon(pos) {
    var C = global.Cesium;
    var v = m.viewer;
    if (!C || !v || !pos) return null;
    var cart = null;
    try {
      var scene = v.scene;
      if (scene.globe && typeof scene.globe.pick === 'function' && v.camera.getPickRay) {
        cart = scene.globe.pick(v.camera.getPickRay(pos), scene);
      }
      if (!cart && typeof v.camera.pickEllipsoid === 'function') cart = v.camera.pickEllipsoid(pos);
    } catch (e) { cart = null; }
    if (!cart) return null;
    var c = C.Cartographic.fromCartesian(cart);
    return { lat: c.latitude * 180 / Math.PI, lon: c.longitude * 180 / Math.PI };
  }

  function onClick(click) {
    if (!activeIds().length || !click || !m.viewer) return null;
    var scene = m.viewer.scene;
    if (scene.globe && scene.globe.show === false) return null;
    var tools = global.SDAMapTools;
    if (tools && typeof tools.isActive === 'function' && tools.isActive()) return null;
    var picked = null;
    try { picked = scene.pick ? scene.pick(click.position) : null; } catch (e) { picked = null; }
    if (picked && picked.id) return null;   // a satellite, ship or pin owns this click
    var ll = pickLatLon(click.position);
    return ll ? describeAt(ll.lat, ll.lon) : null;
  }

  function syncClicks() {
    var C = global.Cesium;
    var want = activeIds().length > 0;
    if (want && !m.handler && C && C.ScreenSpaceEventHandler && C.ScreenSpaceEventType && m.viewer) {
      try {
        m.handler = new C.ScreenSpaceEventHandler(m.viewer.scene.canvas);
        m.handler.setInputAction(onClick, C.ScreenSpaceEventType.LEFT_CLICK);
      } catch (e) { m.handler = null; }
    } else if (!want && m.handler) {
      try { m.handler.destroy(); } catch (e) { /* gone */ }
      m.handler = null;
    }
  }

  // -- panel --------------------------------------------------------------

  var CSS = [
    '.dl-search { width: 100%; box-sizing: border-box; margin: 2px 0 6px; padding: 4px 6px;',
    '  background: rgba(0,0,0,0.35); color: inherit; border: 1px solid rgba(255,255,255,0.18);',
    '  font: inherit; font-size: 11px; }',
    '.dl-summary { font-size: 10px; opacity: 0.8; margin-bottom: 4px; display: flex;',
    '  justify-content: space-between; }',
    '.dl-clear { background: none; border: none; color: var(--hud-color, #ffb000); cursor: pointer;',
    '  font: inherit; font-size: 10px; padding: 0; }',
    '.dl-group-head { font-size: 9px; letter-spacing: 1px; opacity: 0.6; margin: 6px 0 2px;',
    '  text-transform: uppercase; }',
    '.dl-row { display: flex; align-items: baseline; gap: 5px; font-size: 11px; padding: 1px 0;',
    '  cursor: pointer; }',
    '.dl-row input { margin: 0; }',
    '.dl-name { flex: 1 1 auto; min-width: 0; }',
    '.dl-date { flex: 0 1 auto; max-width: 40%; font-size: 9px; opacity: 0.6; text-align: right; }',
    '.dl-badge { font-size: 8px; padding: 0 3px; border: 1px solid rgba(255,255,255,0.3);',
    '  border-radius: 2px; opacity: 0.75; }',
    '.dl-detail { margin: 2px 0 6px 18px; font-size: 10px; }',
    '.dl-detail input[type=range] { width: 100%; }',
    '.dl-legend { display: flex; flex-wrap: wrap; gap: 2px 8px; margin: 3px 0; }',
    '.dl-key { display: inline-flex; align-items: center; gap: 3px; font-size: 9px; }',
    '.dl-swatch { width: 10px; height: 10px; border: 1px solid rgba(255,255,255,0.35);',
    '  display: inline-block; }',
    '.dl-about { opacity: 0.75; margin: 2px 0; }',
    '.dl-credit { opacity: 0.55; font-size: 9px; }',
    '.dl-note { color: #ff8a65; margin: 2px 0; }',
    '.dl-none { font-size: 10px; opacity: 0.6; padding: 4px 0; }'
  ].join('\n');

  function injectStyle(doc) {
    if (!doc || !doc.head || doc.getElementById(STYLE_ID)) return;
    var s = doc.createElement('style');
    s.id = STYLE_ID;
    s.textContent = CSS;
    doc.head.appendChild(s);
  }

  function el(tag, cls, text) {
    var n = global.document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  function zoomNote(e) {
    if (!isNum(e.minLevel)) return '';
    var km = 40075 / Math.pow(2, e.minLevel) * 3;
    var span = km >= 100 ? String(Math.round(km / 100) * 100) : String(Math.round(km));
    return 'Draws once the view is about ' + span + ' km across or closer.';
  }

  function detailFor(e) {
    var box = el('div', 'dl-detail');
    var op = el('label', 'dl-opacity', 'Opacity ');
    var range = el('input');
    range.type = 'range';
    range.setAttribute('min', '0');
    range.setAttribute('max', '100');
    range.setAttribute('step', '5');
    range.value = String(Math.round((own(m.opacity, e.id) ? m.opacity[e.id] : DEFAULT_OPACITY) * 100));
    range.addEventListener('input', function () { setOpacity(e.id, Number(range.value) / 100); });
    op.appendChild(range);
    box.appendChild(op);
    var legend = el('div', 'dl-legend');
    e.legend.forEach(function (row) {
      var key = el('span', 'dl-key');
      var sw = el('span', 'dl-swatch');
      sw.style.background = row[0];
      key.appendChild(sw);
      key.appendChild(el('span', null, row[1]));
      legend.appendChild(key);
    });
    box.appendChild(legend);
    box.appendChild(el('div', 'dl-about', e.about + (zoomNote(e) ? ' ' + zoomNote(e) : '')));
    if (e.kind === 'vector' && DRIVERS.vector && m.layers[e.id] && DRIVERS.vector.detail) {
      DRIVERS.vector.detail(m.layers[e.id], box, el);
    }
    if (m.notes[e.id]) box.appendChild(el('div', 'dl-note', m.notes[e.id]));
    box.appendChild(el('div', 'dl-credit', 'Source: ' + e.credit + ', ' + dateOf(e) + '.'));
    return box;
  }

  function rowFor(e) {
    var wrap = el('div', 'dl-item');
    wrap.setAttribute('data-layer', e.id);
    var row = el('label', 'dl-row');
    row.title = e.about;
    var box = el('input');
    box.type = 'checkbox';
    box.checked = !!m.layers[e.id];
    box.addEventListener('change', function () { setLayer(e.id, !!box.checked); });
    row.appendChild(box);
    row.appendChild(el('span', 'dl-name', e.name));
    if (e.region !== 'World') row.appendChild(el('span', 'dl-badge', REGION_BADGE[e.region] || e.region));
    row.appendChild(el('span', 'dl-date', dateOf(e)));
    wrap.appendChild(row);
    if (m.layers[e.id]) wrap.appendChild(detailFor(e));
    return wrap;
  }

  function render() {
    if (!m.ui) return;
    var ui = m.ui;
    var on = activeIds().length;
    ui.count.textContent = on ? on + ' on' : CATALOG.length + ' free layers';
    ui.clearBtn.style.display = on ? '' : 'none';
    ui.list.replaceChildren();
    var view = viewBox();
    m.coverKey = coverKey(view);
    var away = [];
    var shown = m.filter ? search(m.filter) : CATALOG.filter(function (e) {
      if (m.layers[e.id] || inCoverage(e, view)) return true;
      away.push(e.region);
      return false;
    }).map(function (e) { return e.id; });
    if (away.length) {
      ui.list.appendChild(el('div', 'dl-none', 'National maps for ' + away.join(', ') +
        ' appear when the view is over them (or search for them).'));
    }
    if (!shown.length) {
      ui.list.appendChild(el('div', 'dl-none', 'No layer matches "' + m.filter + '".'));
      return;
    }
    GROUPS.forEach(function (g) {
      var inGroup = CATALOG.filter(function (e) { return e.group === g && shown.indexOf(e.id) >= 0; });
      if (!inGroup.length) return;
      ui.list.appendChild(el('div', 'dl-group-head', g));
      inGroup.forEach(function (e) { ui.list.appendChild(rowFor(e)); });
    });
  }

  // Which bounded entries the view overlaps: the panel redraws only when it changes.
  function coverKey(view) {
    return CATALOG.filter(function (e) { return Array.isArray(e.bounds) && inCoverage(e, view); })
      .map(function (e) { return e.id; }).join(',');
  }

  function onCameraMoved() {
    if (m.ui && !m.filter && coverKey(viewBox()) !== m.coverKey) render();
  }

  function buildUi(mount) {
    injectStyle(global.document);
    while (mount.children && mount.children.length) mount.removeChild(mount.children[0]);
    var panel = el('div', 'panel');
    panel.id = 'datalayers-panel';
    panel.appendChild(el('h3', null, 'Data Layers'));
    var body = el('div', 'panel-body');
    var input = el('input', 'dl-search');
    input.type = 'search';
    input.setAttribute('placeholder', 'Find a layer: water, people, heat, forest...');
    input.setAttribute('aria-label', 'Find a data layer');
    input.addEventListener('input', function () { m.filter = String(input.value || '').trim(); render(); });
    var summary = el('div', 'dl-summary');
    var count = el('span', 'dl-count');
    var clearBtn = el('button', 'dl-clear', 'Clear all');
    clearBtn.setAttribute('type', 'button');
    clearBtn.addEventListener('click', function () { clear(); });
    summary.appendChild(count);
    summary.appendChild(clearBtn);
    var list = el('div', 'dl-list');
    body.appendChild(input);
    body.appendChild(summary);
    body.appendChild(list);
    body.appendChild(el('div', 'dl-credit', 'Click the ground to see what each layer says there.'));
    panel.appendChild(body);
    mount.appendChild(panel);
    return { panel: panel, input: input, count: count, clearBtn: clearBtn, list: list };
  }

  function init(ctx) {
    if (m.handler) { try { m.handler.destroy(); } catch (e) { /* gone */ } }
    m.ctx = ctx || null;
    m.viewer = ctx && ctx.viewer ? ctx.viewer : null;
    m.layers = {};
    m.opacity = {};
    m.errors = {};
    m.notes = {};
    m.handler = null;
    m.filter = '';
    m.ui = ctx && ctx.mount && global.document ? buildUi(ctx.mount) : null;
    if (m.unlisten) { try { m.unlisten(); } catch (e) { /* gone */ } }
    m.unlisten = null;
    var moved = m.viewer && m.viewer.camera && m.viewer.camera.moveEnd;
    if (moved && typeof moved.addEventListener === 'function') {
      m.unlisten = moved.addEventListener(onCameraMoved);
    }
    var stored = load();
    Object.keys(stored).forEach(function (id) { setLayer(id, true, stored[id]); });
    render();
  }

  function setEnabled(on) { if (!on) clear(); else render(); }

  global.SDADataLayers = {
    CATALOG: CATALOG,
    GROUPS: GROUPS.slice(),
    STORE_KEY: STORE_KEY,
    DEFAULT_OPACITY: DEFAULT_OPACITY,
    init: init,
    setEnabled: setEnabled,
    setLayer: setLayer,
    setOpacity: setOpacity,
    clear: clear,
    search: search,
    ranked: ranked,
    find: find,
    get: publicEntry,
    active: active,
    isOn: function (id) { return !!(entry(id) && m.layers[id]); },
    describeAt: describeAt,
    onClick: onClick,
    fold: fold,
    tileUrl: tileUrl,
    tileAt: tileAt,
    legendFor: legendFor,
    domainDate: domainDate,
    registerKind: function (kind, driver) {
      if (kind === 'vector' && driver && typeof driver.add === 'function') DRIVERS.vector = driver;
    },
    inCoverage: function (id, view) { return inCoverage(entry(id), view || null); },
    viewBox: viewBox,
    _setPixelReader: function (fn) { m.readPixel = typeof fn === 'function' ? fn : browserPixel; }
  };
})(typeof window !== 'undefined' ? window : this);
