"""Open land parcels and zoning, where a government publishes them for free.

Google Earth Pro shows parcel lines in a few countries from a paid feed. No free
source covers the world, so this module keeps a registry of the official,
free services that do exist and answers from whichever ones cover a point:

* New Zealand: LINZ NZ Primary Parcels (CC BY 4.0, a free LINZ Data Service
  key in ``LINZ_API_KEY``; the layer is skipped with a sentence without it);
* Australia: NSW, Queensland, Victoria and Tasmania cadastre, NSW and Victoria
  planning zones;
* Canada: ParcelMap BC;
* Europe: the French cadastre and the Geoportail de l'Urbanisme zoning through
  IGN's API Carto, the Dutch Kadaster parcels through PDOK;
* United States: the statewide parcel layers states publish for free (and
  Utah County, New York City and Oahu), and open zoning layers of New York
  City, Seattle, Denver, the Portland metro area, Washington DC and Honolulu.

Every entry was answered live on 2026-11-23 and carries its bounding boxes,
licence, credit and terms page. The US layers were found through the county
parcel atlas of urbankitstudio/atlas (MIT), see THIRD_PARTY.md.

A click asks every service whose box holds the point and returns the parcel's
attributes as published, except owner names and mailing addresses, which are
left out on purpose (the app never helps look a person up; the publisher's own
viewer has them). Outside every box the answer is "No open parcel data here".
Each host is asked through :func:`sda.hostthrottle.wait_turn`, answers are
cached for a day, and a failure or a 429 becomes a sentence, never a 500.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

import httpx

from sda import hostthrottle

USER_AGENT = "vantage/0.2 (worldview parcels and zoning)"
NO_DATA = "No open parcel data here"
ZOOM_IN = "Zoom in to see parcel lines"
VIEW_MAX_DEG = 0.012
VIEW_LIMIT = 300
POINT_PAD_DEG = 0.000005
TIMEOUT_S = 20.0
CACHE_TTL_S = 24 * 3600.0
CACHE_MAX = 256
MAX_RING_POINTS = 800
MAX_VALUE_CHARS = 300
WITHHELD_NOTE = ("Owner names and mailing addresses are left out on purpose; the "
                 "publisher's own records have them.")

KINDS = ("parcel", "zoning")
PROTOCOLS = ("arcgis", "wfs", "ogcapi", "apicarto")

Box = tuple[float, float, float, float]  # west, south, east, north (degrees)

PUBLIC_RECORD = "Public record, free to use (no licence restriction stated)"


@dataclass(frozen=True)
class Service:
    """One free parcel or zoning service and the terms it is published under."""

    id: str
    name: str
    region: str
    kind: str  # "parcel" or "zoning"
    protocol: str  # "arcgis", "wfs", "ogcapi" or "apicarto"
    url: str
    bboxes: tuple[Box, ...]
    licence: str
    credit: str
    terms_url: str
    layer: str = ""  # WFS typeName
    key_env: str = ""  # env var holding a free key, when the service needs one
    area_query: bool = True  # answers a view-box query fast enough to draw lines
    titles: tuple[str, ...] = ()  # card title templates, first non-empty wins
    withhold: tuple[str, ...] = ()  # extra owner or mailing fields of this service

    @property
    def host(self) -> str:
        return urlparse(self.url).hostname or ""


_AU_NSW = ((140.99, -37.51, 159.35, -28.15),)
_AU_VIC = ((140.96, -39.20, 150.00, -33.98),)
_FR = ((-5.20, 41.30, 9.60, 51.10), (55.20, -21.40, 55.90, -20.85),
       (-61.25, 14.38, -60.80, 14.90), (-61.85, 15.83, -61.00, 16.52),
       (-54.60, 2.10, -51.60, 5.80), (45.00, -13.00, 45.30, -12.60))
_NYC = ((-74.26, 40.49, -73.70, 40.92),)
_OAHU = ((-158.29, 21.25, -157.64, 21.72),)

REGISTRY: tuple[Service, ...] = (
    # ---- New Zealand
    Service(
        id="nz-linz-parcels", name="LINZ NZ Primary Parcels", region="New Zealand",
        kind="parcel", protocol="wfs",
        url="https://data.linz.govt.nz/services;key={key}/wfs", layer="layer-50772",
        bboxes=((166.30, -47.40, 178.70, -34.30),),
        licence="CC BY 4.0",
        credit="Sourced from the LINZ Data Service and licensed for reuse under CC BY 4.0",
        terms_url="https://data.linz.govt.nz/layer/50772-nz-primary-parcels/",
        key_env="LINZ_API_KEY", titles=("{appellation}", "{id}"),
    ),
    # ---- Australia
    Service(
        id="au-nsw-lots", name="NSW Cadastre lots", region="New South Wales, Australia",
        kind="parcel", protocol="arcgis",
        url="https://maps.six.nsw.gov.au/arcgis/rest/services/public/NSW_Cadastre/MapServer/9",
        bboxes=_AU_NSW, licence="CC BY 4.0",
        credit="Spatial Services NSW, Department of Customer Service",
        terms_url="https://www.spatial.nsw.gov.au/copyright_and_disclaimer",
        titles=("Lot {lotnumber} {planlabel}", "{lotidstring}"),
    ),
    Service(
        id="au-nsw-zoning", name="NSW Land Zoning (LEP)", region="New South Wales, Australia",
        kind="zoning", protocol="arcgis",
        url="https://mapprod3.environment.nsw.gov.au/arcgis/rest/services/Planning/"
            "EPI_Primary_Planning_Layers/MapServer/2",
        bboxes=_AU_NSW, licence="CC BY 4.0",
        credit="NSW Department of Planning, Housing and Infrastructure",
        terms_url="https://www.planningportal.nsw.gov.au/opendata",
        titles=("{SYM_CODE} {LAY_CLASS}",),
    ),
    Service(
        id="au-qld-parcels", name="Queensland cadastral parcels", region="Queensland, Australia",
        kind="parcel", protocol="arcgis",
        url="https://spatial-gis.information.qld.gov.au/arcgis/rest/services/PlanningCadastre/"
            "LandParcelPropertyFramework/MapServer/4",
        bboxes=((137.99, -29.18, 153.56, -9.14),), licence="CC BY 4.0",
        credit="State of Queensland (Department of Natural Resources and Mines, "
               "Manufacturing and Regional and Rural Development)",
        terms_url="https://www.qld.gov.au/legal/copyright",
        titles=("Lot {lot} on {plan}", "{lotplan}", "{feat_name}", "{parcel_typ}"),
    ),
    Service(
        id="au-vic-parcels", name="Vicmap Property parcels", region="Victoria, Australia",
        kind="parcel", protocol="wfs",
        url="https://opendata.maps.vic.gov.au/geoserver/wfs",
        layer="open-data-platform:v_parcel_mp",
        bboxes=_AU_VIC, licence="CC BY 4.0",
        credit="State of Victoria (Department of Transport and Planning), Vicmap Property",
        terms_url="https://www.land.vic.gov.au/maps-and-spatial/spatial-data/"
                  "vicmap-catalogue/vicmap-property",
        titles=("{parcel_spi}", "{parcel_pfi}"),
    ),
    Service(
        id="au-vic-zoning", name="Vicmap Planning zones", region="Victoria, Australia",
        kind="zoning", protocol="wfs",
        url="https://opendata.maps.vic.gov.au/geoserver/wfs",
        layer="open-data-platform:plan_zone",
        bboxes=_AU_VIC, licence="CC BY 4.0",
        credit="State of Victoria (Department of Transport and Planning), Vicmap Planning",
        terms_url="https://www.land.vic.gov.au/maps-and-spatial/spatial-data/"
                  "vicmap-catalogue/vicmap-planning",
        titles=("{zone_code} {zone_description}",),
    ),
    Service(
        id="au-tas-parcels", name="Tasmania cadastral parcels (the LIST)",
        region="Tasmania, Australia", kind="parcel", protocol="arcgis",
        url="https://services.thelist.tas.gov.au/arcgis/rest/services/Public/"
            "CadastreParcels/MapServer/0",
        bboxes=((143.81, -43.87, 148.51, -39.19),), licence="CC BY 3.0 AU",
        credit="the LIST, State of Tasmania",
        terms_url="https://www.thelist.tas.gov.au/app/content/data/licence",
        titles=("{PROP_ADD}", "Volume {VOLUME} folio {FOLIO}", "PID {PID}"),
    ),
    # ---- Canada
    Service(
        id="ca-bc-parcels", name="ParcelMap BC parcel fabric", region="British Columbia, Canada",
        kind="parcel", protocol="wfs",
        url="https://openmaps.gov.bc.ca/geo/pub/wfs",
        layer="pub:WHSE_CADASTRE.PMBC_PARCEL_FABRIC_POLY_SVW",
        bboxes=((-139.06, 48.30, -114.03, 60.00),),
        licence="Open Government Licence - British Columbia",
        credit="ParcelMap BC, Land Title and Survey Authority of British Columbia",
        terms_url="https://www2.gov.bc.ca/gov/content/data/open-data/"
                  "open-government-licence-bc",
        titles=("PID {PID_FORMATTED}", "{PARCEL_NAME}", "Plan {PLAN_NUMBER}"),
    ),
    # ---- Europe
    Service(
        id="fr-cadastre", name="Cadastre (DGFiP, IGN API Carto)", region="France",
        kind="parcel", protocol="apicarto",
        url="https://apicarto.ign.fr/api/cadastre/parcelle",
        bboxes=_FR, licence="Licence Ouverte 2.0 (Etalab)",
        credit="DGFiP cadastre via IGN API Carto",
        terms_url="https://www.etalab.gouv.fr/licence-ouverte-open-licence/",
        titles=("{nom_com} section {section} parcelle {numero}", "{idu}"),
    ),
    Service(
        id="fr-gpu-zoning", name="Geoportail de l'Urbanisme zones (PLU)", region="France",
        kind="zoning", protocol="apicarto",
        url="https://apicarto.ign.fr/api/gpu/zone-urba",
        bboxes=_FR, licence="Licence Ouverte 2.0 (Etalab)",
        credit="Geoportail de l'Urbanisme via IGN API Carto",
        terms_url="https://www.geoportail-urbanisme.gouv.fr/",
        titles=("{libelle} ({typezone})", "{libelle}"),
    ),
    Service(
        id="nl-brk-parcels", name="Kadaster BRK Kadastrale Kaart (PDOK)", region="Netherlands",
        kind="parcel", protocol="ogcapi",
        url="https://api.pdok.nl/kadaster/brk-kadastrale-kaart/ogc/v1/collections/perceel/items",
        bboxes=((3.20, 50.70, 7.30, 53.60),), licence="CC BY 4.0",
        credit="Kadaster, BRK Kadastrale Kaart via PDOK",
        terms_url="https://www.pdok.nl/introductie/-/article/basisregistratie-kadaster-brk-",
        titles=("{kadastrale_gemeente_waarde} {sectie} {perceelnummer}",),
    ),
    # ---- United States: statewide parcels
    Service(
        id="us-ar-parcels", name="Arkansas statewide parcels", region="Arkansas, USA",
        kind="parcel", protocol="arcgis",
        url="https://gis.arkansas.gov/arcgis/rest/services/FEATURESERVICES/"
            "Planning_Cadastre/FeatureServer/6",
        bboxes=((-94.62, 33.00, -89.64, 36.50),), licence=PUBLIC_RECORD,
        credit="Arkansas GIS Office and county assessors",
        terms_url="https://gis.arkansas.gov/",
        titles=("{adrlabel}", "{parcelid}"),
    ),
    Service(
        id="us-co-parcels", name="Colorado public parcels", region="Colorado, USA",
        kind="parcel", protocol="arcgis",
        url="https://gis.colorado.gov/public/rest/services/Address_and_Parcel/"
            "Colorado_Public_Parcels/FeatureServer/0",
        bboxes=((-109.07, 36.99, -102.04, 41.01),), licence=PUBLIC_RECORD,
        credit="Colorado Governor's Office of Information Technology and county governments",
        terms_url="https://www.arcgis.com/home/item.html?id=55234e04218f47c9868900e439fcbd5a",
        titles=("{situsAdd}", "{parcel_id}"),
    ),
    Service(
        id="us-ct-parcels", name="Connecticut CAMA and parcels", region="Connecticut, USA",
        kind="parcel", protocol="arcgis",
        url="https://services3.arcgis.com/3FL1kr7L4LvwA2Kb/arcgis/rest/services/"
            "Connecticut_CAMA_and_Parcel_Layer_2024/FeatureServer/0",
        bboxes=((-73.73, 40.98, -71.78, 42.06),), licence="CC0",
        credit="Connecticut Office of Policy and Management, CT GIS Office",
        terms_url="https://www.arcgis.com/home/item.html?id=cf3408dd424e4560aa688d0d2fd49d6b",
        area_query=False, titles=("{Location_1}", "{Parcel_ID}"),
        withhold=("Mailing_Address", "Mailing_City", "Mailing_State", "Mailing_Zip"),
    ),
    Service(
        id="us-dc-parcels", name="DC owner polygons (common ownership lots)",
        region="Washington DC, USA", kind="parcel", protocol="arcgis",
        url="https://maps2.dcgis.dc.gov/dcgis/rest/services/DCGIS_DATA/"
            "Property_and_Land_WebMercator/FeatureServer/40",
        bboxes=((-77.12, 38.80, -76.90, 39.00),), licence="CC BY 4.0",
        credit="District of Columbia, Office of the Chief Technology Officer",
        terms_url="https://opendata.dc.gov/pages/terms",
        titles=("{PREMISEADD}", "{SSL}", "Square {SQUARE} lot {LOT}"),
    ),
    Service(
        id="us-de-parcels", name="Delaware state parcels (FirstMap)", region="Delaware, USA",
        kind="parcel", protocol="arcgis",
        url="https://enterprise.firstmap.delaware.gov/arcgis/rest/services/PlanningCadastre/"
            "DE_StateParcels/MapServer/0",
        bboxes=((-75.79, 38.45, -75.04, 39.84),), licence=PUBLIC_RECORD,
        credit="Delaware FirstMap, county governments",
        terms_url="https://firstmap.delaware.gov/",
        titles=("PIN {PIN}",),
    ),
    Service(
        id="us-fl-parcels", name="Florida statewide cadastral", region="Florida, USA",
        kind="parcel", protocol="arcgis",
        url="https://services9.arcgis.com/Gh9awoU677aKree0/arcgis/rest/services/"
            "Florida_Statewide_Cadastral/FeatureServer/0",
        bboxes=((-87.64, 24.39, -79.97, 31.00),), licence=PUBLIC_RECORD,
        credit="Florida Department of Revenue and county property appraisers, via FDEP",
        terms_url="https://www.arcgis.com/home/item.html?id=64a6281f835c4b09a8abcc4e309230de",
        area_query=False, titles=("{PHY_ADDR1}", "{PARCEL_ID}", "{PARCELNO}"),
    ),
    Service(
        id="us-hi-oahu-parcels", name="Oahu parcels (TMK)", region="Oahu, Hawaii, USA",
        kind="parcel", protocol="arcgis",
        url="https://geodata.hawaii.gov/arcgis/rest/services/ParcelsZoning/MapServer/11",
        bboxes=_OAHU, licence=PUBLIC_RECORD,
        credit="City and County of Honolulu, Hawaii Statewide GIS Program",
        terms_url="https://geoportal.hawaii.gov/",
        titles=("TMK {tmk}", "TMK {TMK}"),
    ),
    Service(
        id="us-in-parcels", name="Parcel Boundaries of Indiana", region="Indiana, USA",
        kind="parcel", protocol="arcgis",
        url="https://gisdata.in.gov/server/rest/services/Hosted/"
            "Parcel_Boundaries_of_Indiana_Current/FeatureServer/0",
        bboxes=((-88.10, 37.77, -84.78, 41.77),), licence=PUBLIC_RECORD,
        credit="Indiana Geographic Information Office and county governments",
        terms_url="https://www.in.gov/gis/",
        titles=("{prop_add}", "{state_parcel_id}"),
    ),
    Service(
        id="us-ma-parcels", name="MassGIS property tax parcels", region="Massachusetts, USA",
        kind="parcel", protocol="arcgis",
        url="https://arcgisserver.digital.mass.gov/arcgisserver/rest/services/AGOL/"
            "MassachusettsPropertyTaxParcels/FeatureServer/1",
        bboxes=((-73.51, 41.18, -69.86, 42.89),), licence=PUBLIC_RECORD,
        credit="Commonwealth of Massachusetts, MassGIS (Bureau of Geographic Information)",
        terms_url="https://www.mass.gov/info-details/massgis-data-property-tax-parcels",
        titles=("{SITE}", "{MAP_PAR_ID}", "{LOC_ID}"),
    ),
    Service(
        id="us-mt-parcels", name="Montana cadastral parcels", region="Montana, USA",
        kind="parcel", protocol="arcgis",
        url="https://gisservice.mt.gov/arcgis/rest/services/msdi_cadastral_map_v1/MapServer/1",
        bboxes=((-116.18, 44.23, -103.61, 49.19),), licence=PUBLIC_RECORD,
        credit="Montana State Library and Department of Revenue",
        terms_url="https://msl.mt.gov/geoinfo/",
        titles=("{AddressLine1}", "{PARCELID}", "{CountyName} County parcel"),
    ),
    Service(
        id="us-nc-parcels", name="NC OneMap parcels", region="North Carolina, USA",
        kind="parcel", protocol="arcgis",
        url="https://services.nconemap.gov/secure/rest/services/NC1Map_Parcels/MapServer/1",
        bboxes=((-84.33, 33.84, -75.40, 36.59),), licence=PUBLIC_RECORD,
        credit="NC OneMap, North Carolina counties and the Eastern Band of Cherokee Indians",
        terms_url="https://www.nconemap.gov/",
        titles=("{siteadd}", "Parcel {parno}"),
        withhold=("mcity", "mstate", "mzip", "munit"),
    ),
    Service(
        id="us-nj-parcels", name="New Jersey parcels and MOD-IV", region="New Jersey, USA",
        kind="parcel", protocol="arcgis",
        url="https://maps.nj.gov/arcgis/rest/services/Framework/Cadastral/MapServer/0",
        bboxes=((-75.57, 38.92, -73.88, 41.36),), licence=PUBLIC_RECORD,
        credit="NJ Office of GIS (NJOGIS) and the Division of Taxation",
        terms_url="https://njogis-newjersey.opendata.arcgis.com/",
        titles=("{PROP_LOC}", "Block {PCLBLOCK} lot {PCLLOT}"),
        withhold=("ST_ADDRESS", "CITY_STATE", "ZIP_CODE", "ZIP5", "ZIP_PLUS4"),
    ),
    Service(
        id="us-ny-parcels", name="NYS tax parcels (public)", region="New York State, USA",
        kind="parcel", protocol="arcgis",
        url="https://nysgeohub.ny.gov/arcgis/rest/services/Parcels/"
            "NYS_Tax_Parcels_Public/MapServer/1",
        bboxes=((-79.77, 40.48, -71.78, 45.02),), licence=PUBLIC_RECORD,
        credit="NYS Office of Information Technology Services, ORPTS and contributing counties",
        terms_url="https://www.arcgis.com/home/item.html?id=8af5cef967f8474a9f262684b8908737",
        titles=("{PARCEL_ADDR}", "{PRINT_KEY}"),
    ),
    Service(
        id="us-nyc-pluto", name="NYC MapPLUTO tax lots", region="New York City, USA",
        kind="parcel", protocol="arcgis",
        url="https://services5.arcgis.com/GfwWNkhOj9bNBqoJ/arcgis/rest/services/"
            "MAPPLUTO/FeatureServer/0",
        bboxes=_NYC, licence="NYC Open Data terms of use (free)",
        credit="NYC Department of City Planning, MapPLUTO",
        terms_url="https://www.nyc.gov/site/planning/data-maps/open-data/dwn-pluto-mappluto.page",
        titles=("{Address}", "BBL {BBL}"),
    ),
    Service(
        id="us-ut-utah-county", name="Utah County parcels (UGRC LIR)",
        region="Utah County, Utah, USA", kind="parcel", protocol="arcgis",
        url="https://services1.arcgis.com/99lidPhWCzftIe9K/ArcGIS/rest/services/"
            "Parcels_Utah_LIR/FeatureServer/0",
        bboxes=((-112.22, 39.77, -110.85, 40.58),), licence=PUBLIC_RECORD,
        credit="Utah Geospatial Resource Center (UGRC) and Utah County",
        terms_url="https://gis.utah.gov/products/sgid/cadastre/parcels/",
        titles=("{PARCEL_ADD}", "{PARCEL_ID}"),
    ),
    Service(
        id="us-vt-parcels", name="Vermont parcels (VCGI)", region="Vermont, USA",
        kind="parcel", protocol="arcgis",
        url="https://services1.arcgis.com/BkFxaEFNwHqX3tAw/arcgis/rest/services/"
            "FS_VCGI_VTPARCELS_WM_NOCACHE_v2/FeatureServer/1",
        bboxes=((-73.44, 42.72, -71.46, 45.02),), licence=PUBLIC_RECORD,
        credit="Vermont Center for Geographic Information (VCGI) and Vermont towns",
        terms_url="https://www.arcgis.com/home/item.html?id=684874ccc2544544b66ec6fd3c15b171",
        titles=("{E911ADDR}", "{SPAN}", "{PARCID}"),
    ),
    Service(
        id="us-wa-parcels", name="Washington State parcels", region="Washington State, USA",
        kind="parcel", protocol="arcgis",
        url="https://services.arcgis.com/jsIt88o09Q0r1j8h/arcgis/rest/services/"
            "Current_Parcels/FeatureServer/0",
        bboxes=((-124.85, 45.54, -116.91, 49.00),), licence=PUBLIC_RECORD,
        credit="Washington Technology Solutions (WaTech) and Washington counties",
        terms_url="https://geo.wa.gov/",
        titles=("{SITUS_ADDRESS}", "{PARCEL_ID_NR}"),
    ),
    Service(
        id="us-wv-parcels", name="West Virginia parcels", region="West Virginia, USA",
        kind="parcel", protocol="arcgis",
        url="https://services.wvgis.wvu.edu/arcgis/rest/services/Planning_Cadastre/"
            "WV_Parcels/MapServer/0",
        bboxes=((-82.65, 37.20, -77.72, 40.64),), licence=PUBLIC_RECORD,
        credit="WV GIS Technical Center and the WV Property Tax Division",
        terms_url="https://www.mapwv.gov/",
        titles=("{FullPhysicalAddress}", "{GISPID}"),
    ),
    # ---- United States: open city zoning
    Service(
        id="us-nyc-zoning", name="NYC zoning districts", region="New York City, USA",
        kind="zoning", protocol="arcgis",
        url="https://services5.arcgis.com/GfwWNkhOj9bNBqoJ/arcgis/rest/services/"
            "nyzd/FeatureServer/0",
        bboxes=_NYC, licence="NYC Open Data terms of use (free)",
        credit="NYC Department of City Planning",
        terms_url="https://www.nyc.gov/site/planning/data-maps/open-data.page",
        titles=("{ZONEDIST}",),
    ),
    Service(
        id="us-sea-zoning", name="Seattle land use zoning", region="Seattle, USA",
        kind="zoning", protocol="arcgis",
        url="https://services.arcgis.com/ZOyb2t4B0UYuYNYH/arcgis/rest/services/"
            "Current_Land_Use_Zoning_Category_new/FeatureServer/0",
        bboxes=((-122.45, 47.49, -122.23, 47.74),), licence="Open Data Commons (City of Seattle)",
        credit="City of Seattle, Office of Planning and Community Development",
        terms_url="https://data.seattle.gov/",
        titles=("{ZONELUT} {ZONELUT_DESC}", "{ZONING}"),
    ),
    Service(
        id="us-den-zoning", name="Denver zoning", region="Denver, USA",
        kind="zoning", protocol="arcgis",
        url="https://services1.arcgis.com/zdB7qR0BtYrg0Xpl/arcgis/rest/services/"
            "ODC_ZONE_ZONING_A/FeatureServer/209",
        bboxes=((-105.11, 39.61, -104.59, 39.92),), licence="CC BY 3.0 (Denver Open Data)",
        credit="City and County of Denver",
        terms_url="https://opendata-geospatialdenver.hub.arcgis.com/",
        titles=("{ZONE_DESCRIPTION}", "{ZONE_DISTRICT}"),
    ),
    Service(
        id="us-pdx-zoning", name="Portland metro zoning (RLIS)", region="Portland metro, USA",
        kind="zoning", protocol="arcgis",
        url="https://services2.arcgis.com/McQ0OlIABe29rJJy/arcgis/rest/services/"
            "Zoning/FeatureServer/1",
        bboxes=((-123.51, 44.85, -121.64, 45.81),), licence="RLIS Open Database licence (ODbL)",
        credit="Oregon Metro RLIS and member cities and counties",
        terms_url="https://rlisdiscovery.oregonmetro.gov/",
        titles=("{ZONE} ({CITY})", "{ZONE_CLASS}"),
    ),
    Service(
        id="us-dc-zoning", name="DC zoning (ZR16)", region="Washington DC, USA",
        kind="zoning", protocol="arcgis",
        url="https://maps2.dcgis.dc.gov/dcgis/rest/services/DCGIS_DATA/"
            "Planning_Landuse_and_Zoning_WebMercator/MapServer/3",
        bboxes=((-77.12, 38.79, -76.90, 39.00),), licence="CC BY 4.0",
        credit="District of Columbia, Office of Zoning and OCTO",
        terms_url="https://opendata.dc.gov/pages/terms",
        titles=("{ZONING_LABEL} {ZONE_DESCRIPTION}", "{ZONING}"),
    ),
    Service(
        id="us-hnl-zoning", name="Honolulu zoning", region="Oahu, Hawaii, USA",
        kind="zoning", protocol="arcgis",
        url="https://geodata.hawaii.gov/arcgis/rest/services/ParcelsZoning/MapServer/3",
        bboxes=_OAHU, licence=PUBLIC_RECORD,
        credit="City and County of Honolulu, Hawaii Statewide GIS Program",
        terms_url="https://geoportal.hawaii.gov/",
        titles=("{zone_class}", "{ZONE_CLASS}", "{zoning}"),
    ),
)

# Services tried on 2026-11-23 and left out, with the reason (shown by /sources).
DROPPED: tuple[tuple[str, str], ...] = (
    ("Tennessee statewide parcels (tnmap.tn.gov)", "the service asks for a token"),
    ("Texas StratMap land parcels", "the feature service was not found at its address"),
    ("Wisconsin statewide parcels", "published as a download only, no live service found"),
    ("Nebraska statewide parcels", "terms say official, internal use by the State only"),
    ("Mississippi MDEQ parcels", "no licence or terms stated"),
    ("Maryland property data", "published as parcel points, not parcel shapes"),
)

_ID_FIELD_RE = re.compile(
    r"^(objectid|fid|gid|globalid|shape|shape[._]{1,2}(area|len|length)|"
    r"st_(area|perimeter|length)\(shape\)|shape_(area|length))$", re.IGNORECASE)
_OWNER_RE = re.compile(
    r"owner|ownname|^own|taxpayer|mail|grantee|grantor|co_?own|care_?of|^c_?o_?name$",
    re.IGNORECASE)
_DATE_NAME_RE = re.compile(r"date|_dt$|^dt_|created|modified|updated|lastupd", re.IGNORECASE)
_OWNER_KIND_RE = re.compile(r"(type|class|kind)$", re.IGNORECASE)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_TEMPLATE_RE = re.compile(r"\{([^{}]+)\}")
_SPACE_RE = re.compile(r"\s+")

# key -> (monotonic time, value)
_cache: dict[tuple[Any, ...], tuple[float, Any]] = {}


def clear_cache() -> None:
    """Forget every cached answer (tests)."""
    _cache.clear()


def _cached(key: tuple[Any, ...]) -> Any:
    hit = _cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1]
    return None


def _store(key: tuple[Any, ...], value: Any) -> None:
    if len(_cache) >= CACHE_MAX:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (time.monotonic(), value)


# ---------------------------------------------------------------- registry lookups


def service(service_id: str) -> Service | None:
    """The registry entry with this id."""
    for s in REGISTRY:
        if s.id == service_id:
            return s
    return None


def in_box(lat: float, lon: float, box: Box) -> bool:
    """True when the point lies in a west, south, east, north box (edges included)."""
    w, s, e, n = box
    return s <= lat <= n and w <= lon <= e


def services_at(lat: float, lon: float, kind: str | None = None) -> list[Service]:
    """Every service whose bounding boxes hold the point, in registry order."""
    return [s for s in REGISTRY
            if (kind is None or s.kind == kind) and any(in_box(lat, lon, b) for b in s.bboxes)]


def services_in(south: float, west: float, north: float, east: float,
                kind: str | None = None) -> list[Service]:
    """Every service whose bounding boxes overlap the view box."""
    out = []
    for s in REGISTRY:
        if kind is not None and s.kind != kind:
            continue
        if any(not (e < west or w > east or n < south or so > north)
               for w, so, e, n in s.bboxes):
            out.append(s)
    return out


def key_for(svc: Service) -> str:
    """The free key a service needs, from its env var ("" when unset or not needed)."""
    return os.environ.get(svc.key_env, "").strip() if svc.key_env else ""


def source_row(svc: Service) -> dict[str, Any]:
    """What a card or the sources list says about a service (never its key)."""
    return {
        "id": svc.id, "name": svc.name, "region": svc.region, "kind": svc.kind,
        "licence": svc.licence, "credit": svc.credit, "terms_url": svc.terms_url,
        "bboxes": [list(b) for b in svc.bboxes], "area_query": svc.area_query,
        "needs_key": svc.key_env or None,
        "available": not svc.key_env or bool(key_for(svc)),
    }


# ---------------------------------------------------------------- requests


def _box_str(west: float, south: float, east: float, north: float) -> str:
    return f"{west:.7f},{south:.7f},{east:.7f},{north:.7f}"


def _polygon_geojson(west: float, south: float, east: float, north: float) -> str:
    ring = [[west, south], [east, south], [east, north], [west, north], [west, south]]
    return json.dumps({"type": "Polygon", "coordinates": [ring]}, separators=(",", ":"))


def box_request(svc: Service, south: float, west: float, north: float, east: float,
                limit: int = VIEW_LIMIT, key: str = "") -> tuple[str, dict[str, Any]]:
    """(URL, query parameters) asking ``svc`` for features in a box, in lon/lat degrees."""
    if svc.protocol == "arcgis":
        params: dict[str, Any] = {
            "geometry": _box_str(west, south, east, north),
            "geometryType": "esriGeometryEnvelope", "inSR": 4326,
            "spatialRel": "esriSpatialRelIntersects", "outFields": "*",
            "returnGeometry": "true", "outSR": 4326, "f": "geojson",
            "resultRecordCount": limit,
        }
        span = max(north - south, east - west)
        if span > 10 * POINT_PAD_DEG:
            # Lines a tenth of a screen pixel apart are not worth sending.
            params["maxAllowableOffset"] = f"{span / 1000:.8f}"
        return svc.url + "/query", params
    if svc.protocol == "wfs":
        return svc.url.replace("{key}", key), {
            "service": "WFS", "version": "1.0.0", "request": "GetFeature",
            "typeName": svc.layer, "outputFormat": "application/json",
            "srsName": "EPSG:4326", "maxFeatures": limit,
            "bbox": _box_str(west, south, east, north) + ",EPSG:4326",
        }
    if svc.protocol == "ogcapi":
        return svc.url, {"f": "json", "limit": limit,
                         "bbox": _box_str(west, south, east, north)}
    if svc.protocol == "apicarto":
        return svc.url, {"geom": _polygon_geojson(west, south, east, north), "_limit": limit}
    raise ValueError(f"unknown protocol {svc.protocol}")


def point_request(svc: Service, lat: float, lon: float,
                  key: str = "") -> tuple[str, dict[str, Any]]:
    """(URL, query parameters) asking ``svc`` for the features under a point."""
    if svc.protocol == "arcgis":
        return svc.url + "/query", {
            "geometry": f"{lon:.7f},{lat:.7f}", "geometryType": "esriGeometryPoint",
            "inSR": 4326, "spatialRel": "esriSpatialRelIntersects", "outFields": "*",
            "returnGeometry": "true", "outSR": 4326, "f": "geojson",
        }
    if svc.protocol == "apicarto":
        geom = json.dumps({"type": "Point", "coordinates": [round(lon, 7), round(lat, 7)]},
                          separators=(",", ":"))
        return svc.url, {"geom": geom, "_limit": 10}
    d = POINT_PAD_DEG
    return box_request(svc, lat - d, lon - d, lat + d, lon + d, limit=10, key=key)


# ---------------------------------------------------------------- parsing


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) else None


def display_value(name: str, value: Any) -> str | None:
    """An attribute value as a card shows it, or None when it is empty.

    Epoch milliseconds in a field whose name says it is a date (as ArcGIS sends
    date fields) become YYYY-MM-DD; everything else is shown as published.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        f = _num(value)
        if f is None:
            return None
        if _DATE_NAME_RE.search(name) and 1e11 <= abs(f) <= 4.2e12:
            return (_EPOCH + timedelta(milliseconds=f)).strftime("%Y-%m-%d")
        if float(f).is_integer() and abs(f) < 1e15:
            return str(int(f))
        return f"{f:.6g}" if abs(f) < 1e-3 else str(round(f, 4))
    text = json.dumps(value, ensure_ascii=True) if isinstance(value, (list, dict)) else str(value)
    text = _SPACE_RE.sub(" ", text).strip()
    if not text:
        return None
    if len(text) > MAX_VALUE_CHARS:
        text = text[: MAX_VALUE_CHARS - 3].rstrip() + "..."
    return text


def is_withheld(svc: Service, name: str) -> bool:
    """True for an owner name or mailing address field, which is never passed on.

    An owner *type* or class (public, private, crown) says nothing about a person
    and stays.
    """
    if name in svc.withhold:
        return True
    return bool(_OWNER_RE.search(name)) and not _OWNER_KIND_RE.search(name)


def attributes(svc: Service, props: Mapping[str, Any]) -> tuple[list[list[str]], int]:
    """([[field, value], ...] as published, number of owner fields left out).

    Internal ids and geometry measures (OBJECTID, Shape__Area, ...) and empty
    values are dropped; owner names and mailing addresses are counted and left out.
    """
    rows: list[list[str]] = []
    withheld = 0
    for name, value in props.items():
        name = str(name)
        if _ID_FIELD_RE.match(name):
            continue
        shown = display_value(name, value)
        if shown is None:
            continue
        if is_withheld(svc, name):
            withheld += 1
            continue
        rows.append([name, shown])
    return rows, withheld


def title_for(svc: Service, props: Mapping[str, Any]) -> str:
    """The first title template whose fields are all present, else a plain name."""
    for tpl in svc.titles:
        fields = _TEMPLATE_RE.findall(tpl)
        values = {f: display_value(f, props.get(f)) for f in fields}
        if fields and all(values.values()):
            if any(is_withheld(svc, f) for f in fields):
                continue
            text = tpl
            for f, v in values.items():
                text = text.replace("{" + f + "}", v or "")
            return _SPACE_RE.sub(" ", text).strip()
    return "Zoning district" if svc.kind == "zoning" else "Land parcel"


def _ring(coords: Any) -> list[list[float]] | None:
    if not isinstance(coords, list):
        return None
    pts: list[list[float]] = []
    for p in coords:
        if not isinstance(p, (list, tuple)) or len(p) < 2:
            continue
        x, y = _num(p[0]), _num(p[1])
        if x is None or y is None or not (-180 <= x <= 180 and -90 <= y <= 90):
            continue
        pts.append([round(x, 7), round(y, 7)])
    if len(pts) < 3:
        return None
    if pts[0] != pts[-1]:
        pts.append(list(pts[0]))
    if len(pts) > MAX_RING_POINTS:
        step = math.ceil(len(pts) / MAX_RING_POINTS)
        pts = pts[:-1:step] + [pts[-1]]
        if pts[0] != pts[-1]:
            pts.append(list(pts[0]))
    return pts


def polygons(geometry: Any) -> list[list[list[list[float]]]]:
    """A GeoJSON Polygon or MultiPolygon as [polygon][ring][point] = [lon, lat]."""
    if not isinstance(geometry, Mapping):
        return []
    kind = geometry.get("type")
    coords = geometry.get("coordinates")
    if kind == "Polygon":
        parts = [coords]
    elif kind == "MultiPolygon" and isinstance(coords, list):
        parts = coords
    else:
        return []
    out = []
    for part in parts:
        if not isinstance(part, list):
            continue
        rings = [r for r in (_ring(c) for c in part) if r]
        if rings:
            out.append(rings)
    return out


def _in_ring(lat: float, lon: float, ring: Sequence[Sequence[float]]) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def contains(polys: Sequence[Sequence[Sequence[Sequence[float]]]], lat: float,
             lon: float) -> bool:
    """True when the point is inside a polygon's outer ring and outside its holes."""
    for rings in polys:
        if rings and _in_ring(lat, lon, rings[0]) and \
                not any(_in_ring(lat, lon, h) for h in rings[1:]):
            return True
    return False


def parse_features(svc: Service, data: Any) -> list[dict[str, Any]]:
    """Features from a GeoJSON FeatureCollection answer, ready for a card and a line."""
    out: list[dict[str, Any]] = []
    if not isinstance(data, Mapping):
        return out
    for f in data.get("features") or []:
        if not isinstance(f, Mapping):
            continue
        props = f.get("properties")
        props = props if isinstance(props, Mapping) else {}
        polys = polygons(f.get("geometry"))
        rows, withheld = attributes(svc, props)
        out.append({
            "service": svc.id, "source": svc.name, "kind": svc.kind,
            "title": title_for(svc, props), "attributes": rows, "withheld": withheld,
            "polygons": polys, "credit": svc.credit, "licence": svc.licence,
            "terms_url": svc.terms_url,
        })
    return out


# ---------------------------------------------------------------- fetching


def busy_sentence(svc: Service) -> str:
    return f"{svc.name} asked the app to slow down (HTTP 429); try again in a minute."


def down_sentence(svc: Service) -> str:
    return f"{svc.name} did not answer (offline or busy); try again in a moment."


def key_sentence(svc: Service) -> str:
    return (f"{svc.name} needs a free key: set {svc.key_env} (a free account at "
            f"{urlparse(svc.terms_url).hostname}, no card).")


def refused_sentence(svc: Service) -> str:
    return f"{svc.name} refused the key in {svc.key_env}; check it."


async def fetch_json(svc: Service, url: str, params: dict[str, Any]) -> tuple[Any, int]:
    """(JSON answer or None, HTTP status, 0 when the call itself failed)."""
    await hostthrottle.wait_turn(svc.host)
    try:
        async with httpx.AsyncClient(
            timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT}, follow_redirects=True,
        ) as client:
            resp = await client.get(url, params=params)
    except httpx.HTTPError:
        return None, 0
    if resp.status_code != 200:
        return None, resp.status_code
    try:
        return resp.json(), 200
    except ValueError:
        return None, 0


async def _ask(svc: Service, url: str, params: dict[str, Any],
               cache_key: tuple[Any, ...]) -> tuple[list[dict[str, Any]] | None, str | None]:
    """(features, None) or (None, a sentence for the user)."""
    hit = _cached(cache_key)
    if hit is not None:
        return hit, None
    data, status = await fetch_json(svc, url, params)
    if data is None or not isinstance(data, Mapping) or "error" in data:
        if status == 429:
            return None, busy_sentence(svc)
        if status in (401, 403) and svc.key_env:
            return None, refused_sentence(svc)
        return None, down_sentence(svc)
    feats = parse_features(svc, data)
    _store(cache_key, feats)
    return feats, None


async def features_at(svc: Service, lat: float, lon: float
                      ) -> tuple[list[dict[str, Any]] | None, str | None]:
    """The features of one service under a point, or a sentence saying why not."""
    key = key_for(svc)
    if svc.key_env and not key:
        return None, key_sentence(svc)
    url, params = point_request(svc, lat, lon, key=key)
    feats, err = await _ask(svc, url, params, ("at", svc.id, round(lat, 6), round(lon, 6)))
    if feats is None:
        return None, err
    if svc.protocol != "arcgis":
        # Box and point-buffer answers may hold the neighbours too.
        feats = [f for f in feats if contains(f["polygons"], lat, lon)]
    return feats, None


async def parcel_at(lat: float, lon: float) -> dict[str, Any]:
    """The parcels and zoning under a point from every service that covers it."""
    svcs = services_at(lat, lon)
    out: dict[str, Any] = {"lat": round(lat, 6), "lon": round(lon, 6), "parcels": [],
                           "zoning": [], "notes": [], "sources": [],
                           "covered": bool(svcs), "message": None}
    if not svcs:
        out["message"] = NO_DATA
        return out
    results = await asyncio.gather(*(features_at(s, lat, lon) for s in svcs))
    asked: list[Service] = []
    for svc, (feats, err) in zip(svcs, results, strict=True):
        if err:
            out["notes"].append(err)
            continue
        asked.append(svc)
        out["sources"].append(source_row(svc))
        for f in feats or []:
            out["parcels" if svc.kind == "parcel" else "zoning"].append(f)
    if any(f["withheld"] for f in out["parcels"] + out["zoning"]):
        out["notes"].append(WITHHELD_NOTE)
    if not out["parcels"] and not out["zoning"]:
        if asked:
            names = ", ".join(s.name for s in asked)
            out["message"] = (f"No parcel at this spot in {names}; it may be a road, water, "
                              "or just outside what they cover.")
        else:
            out["message"] = out["notes"][0] if out["notes"] else NO_DATA
    return out


def lon_span(west: float, east: float) -> float:
    """Degrees of longitude from west to east, across 180 when east < west."""
    return east - west if east >= west else east + 360.0 - west


def check_view(south: float, west: float, north: float, east: float) -> None:
    """Raise ValueError(ZOOM_IN) for an empty box or one wider than VIEW_MAX_DEG."""
    span = lon_span(west, east)
    if not south < north or span <= 0:
        raise ValueError(ZOOM_IN)
    if north - south > VIEW_MAX_DEG or span > VIEW_MAX_DEG:
        raise ValueError(ZOOM_IN)


async def features_in(south: float, west: float, north: float, east: float,
                      kind: str = "parcel") -> dict[str, Any]:
    """Parcel (or zoning) shapes in a small view box, from every service that covers it.

    A box whose east edge is west of its west edge crosses the antimeridian and
    is asked for in two halves.
    """
    check_view(south, west, north, east)
    if east < west:
        a = await _features_in_box(south, west, north, 180.0, kind)
        b = await _features_in_box(south, -180.0, north, east, kind)
        merged = dict(a)
        for k in ("features", "notes"):
            merged[k] = a[k] + [x for x in b[k] if x not in a[k]]
        seen = {r["id"] for r in a["sources"]}
        merged["sources"] = a["sources"] + [r for r in b["sources"] if r["id"] not in seen]
        merged["covered"] = a["covered"] or b["covered"]
        merged["message"] = None if merged["covered"] else NO_DATA
        return merged
    return await _features_in_box(south, west, north, east, kind)


async def _features_in_box(south: float, west: float, north: float, east: float,
                           kind: str) -> dict[str, Any]:
    svcs = services_in(south, west, north, east, kind=kind)
    out: dict[str, Any] = {"kind": kind, "features": [], "notes": [], "sources": [],
                           "covered": bool(svcs), "message": None if svcs else NO_DATA}
    tasks = []
    keep: list[Service] = []
    for svc in svcs:
        if not svc.area_query:
            out["notes"].append(f"{svc.name} answers clicks only; its lines are not drawn.")
            out["sources"].append(source_row(svc))
            continue
        key = key_for(svc)
        if svc.key_env and not key:
            out["notes"].append(key_sentence(svc))
            continue
        url, params = box_request(svc, south, west, north, east, key=key)
        ck = ("in", svc.id, round(south, 5), round(west, 5), round(north, 5), round(east, 5))
        tasks.append(_ask(svc, url, params, ck))
        keep.append(svc)
    results = await asyncio.gather(*tasks)
    for svc, (feats, err) in zip(keep, results, strict=True):
        if err:
            out["notes"].append(err)
            continue
        out["sources"].append(source_row(svc))
        out["features"].extend(feats or [])
    return out
