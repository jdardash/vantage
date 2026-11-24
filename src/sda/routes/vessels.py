"""Ship card and port board over the shared AISStream subscription.

* GET /api/vessels/{mmsi}     particulars (IMO, call sign, type, size, draught),
                              destination, reported ETA, a sea-route ETA estimate
                              with its route line, the last 10 inferred port calls,
                              and sanctions flags (MMSI or IMO match)
* GET /api/ports/{id}/board   in port now, arrived and departed in the last 24 h,
                              and vessels whose destination names the port; *id*
                              is a catalog id (port-31140), a UN/LOCODE or a name

Static data comes from AIS messages 5 and 24 (sda.vesselinfo), ports from the
NGA World Port Index (sda.ports), routes from searoute when the [marine] extra
is installed. ETAs from a route and port calls from positions are estimates and
every answer says so. ``AISSTREAM_API_KEY`` is read server-side and never
returned; without it both endpoints still answer 200 with a sentence.
"""

from __future__ import annotations

import re
import time
from typing import Any

from fastapi import APIRouter, HTTPException
from starlette.concurrency import run_in_threadpool

from sda import maritime, ports, sanctions, vesselinfo

router = APIRouter(tags=["Maritime"])

_MMSI = re.compile(r"^\d{6,9}$")
SOURCES = ("AISStream (AIS messages 1-3, 5 and 24); ports: NGA World Port Index (public "
           "domain); sea routes: searoute (Apache-2.0)")


def _status() -> dict[str, Any]:
    key = maritime.ais_key()
    if not key:
        return {"key_configured": False, "connected": False, "error": maritime.KEY_MISSING}
    maritime.touch_stream(key)
    st = maritime.ais_status()
    return {"key_configured": True, "connected": st["connected"], "error": st["error"]}


def _position(mmsi: str, now: float) -> dict[str, Any] | None:
    row = next((r for r in maritime.ais_rows() if str(r.get("mmsi")) == mmsi), None)
    if row is None:
        latest = vesselinfo.latest(mmsi)
        if latest is None:
            return None
        return {"lat": round(latest["lat"], 5), "lon": round(latest["lon"], 5),
                "sog_kn": latest["sog_kn"], "cog_deg": None, "heading_deg": None,
                "nav_status": None, "name": "", "time_utc": vesselinfo.iso(latest["t"]),
                "age_s": round(now - latest["t"], 1)}
    received = float(row.get("received") or now)
    return {"lat": round(float(row["lat"]), 5), "lon": round(float(row["lon"]), 5),
            "sog_kn": maritime.clean_sog(row.get("sog_kn")),
            "cog_deg": maritime.clean_cog(row.get("cog_deg")),
            "heading_deg": row.get("heading_deg") if row.get("heading_deg") != 511 else None,
            "nav_status": maritime.clean_nav(row.get("nav_status")),
            "name": str(row.get("name") or ""), "time_utc": str(row.get("time_utc") or ""),
            "age_s": round(now - received, 1)}


def _particulars(rec: dict[str, Any] | None, now: float) -> dict[str, Any] | None:
    if not rec:
        return None
    t = rec.get("static_time")
    return {
        "imo": rec.get("imo"), "callsign": rec.get("callsign") or "",
        "type_code": rec.get("type_code"), "type_name": rec.get("type_name") or "",
        "length_m": rec.get("length_m"), "beam_m": rec.get("beam_m"),
        "draught_m": rec.get("draught_m"), "ais_class": rec.get("ais_class"),
        "reported_at": vesselinfo.iso(t), "age_s": None if t is None else round(now - t, 1),
    }


EQUASIS_URL = "https://www.equasis.org/EquasisWeb/restricted/ShipInfo?fs=Search&P_IMO="


def links(rec: dict[str, Any] | None) -> list[dict[str, str]]:
    """Link-outs built from the IMO number. Equasis is never fetched or scraped here."""
    imo = (rec or {}).get("imo")
    if not imo or not str(imo).isdigit():
        return []
    return [{"label": "Owner and manager on Equasis (free registration)",
             "url": EQUASIS_URL + str(imo)}]


def build_vessel(mmsi: str, now: float, router_fn: vesselinfo.Router | None = None
                 ) -> dict[str, Any]:
    """The card answer for one MMSI (no stream handling; the route adds that)."""
    rec = vesselinfo.particulars(mmsi)
    pos = _position(mmsi, now)
    idx = ports.get_index()
    name = (rec or {}).get("name") or (pos or {}).get("name") or ""
    dest = vesselinfo.destination_block(rec, now)
    port = idx.resolve(dest["current"]) if dest.get("current") else None
    dest["port"] = port.as_dict() if port else None

    eta: dict[str, Any]
    if dest.get("stale"):
        eta = {"eta_reported": None, "eta_estimate": None, "estimate": True, "route": [],
               "sentence": vesselinfo.ESTIMATE_SENTENCE,
               "reason": "The destination is over 48 hours old, so no ETA is worked out "
                         "from it."}
    elif port is None:
        reason = ("No destination reported." if not dest.get("current") else
                  f"The destination \"{dest['current']}\" does not name a port in the World "
                  "Port Index." if idx.available else ports.NO_CATALOG)
        eta = {"eta_reported": dest.get("eta_reported"), "eta_estimate": None,
               "estimate": True, "route": [], "sentence": vesselinfo.ESTIMATE_SENTENCE,
               "reason": reason}
    elif pos is not None and port.contains(pos["lat"], pos["lon"]):
        eta = {"eta_reported": dest.get("eta_reported"), "eta_estimate": None,
               "estimate": True, "route": [], "sentence": vesselinfo.ESTIMATE_SENTENCE,
               "reason": f"Already inside the {port.name} port area."}
    else:
        eta = ports.eta_for(mmsi, rec or {}, port, now, router=router_fn)

    calls = ports.port_calls(mmsi, now - 30 * 86400.0, now, idx=idx)
    _pts, history_source = vesselinfo.positions(mmsi, now - vesselinfo.HISTORY_S, now)
    out: dict[str, Any] = {
        "mmsi": mmsi, "name": name, "found": bool(rec or pos),
        "position": pos,
        "particulars": _particulars(rec, now),
        "particulars_note": None if rec else (
            "No static report (AIS message 5 or 24) received for this vessel yet; ships send "
            "one every 6 minutes."),
        "destination": dest, "eta": eta,
        "port_calls": [{k: v for k, v in c.items() if not k.endswith("_t")} for c in calls],
        "port_calls_note": ports.CALL_RULE + (
            " Positions come from the track archive." if history_source == "archive" else
            f" Positions held in memory for the last {int(vesselinfo.HISTORY_S // 3600)} h "
            "while the AIS layer is on."),
        "links": links(rec),
        "ports_available": idx.available,
        "ports_hint": None if idx.available else ports.NO_CATALOG,
        "source": SOURCES,
    }
    if not out["found"]:
        out["message"] = ("Nothing received for MMSI " + mmsi + " since this server opened "
                          "the AIS stream.")
    store = sanctions.get_store()
    store.ensure_loaded()
    out.update(maritime.sanction_flags({"mmsi": mmsi, "name": name}, store))
    return out


@router.get("/api/vessels/{mmsi}",
            summary="Ship particulars, destination, ETA (reported and estimated), port calls")
async def vessel_card(mmsi: str) -> dict:
    mmsi = mmsi.strip()
    if not _MMSI.match(mmsi):
        raise HTTPException(status_code=422, detail="An MMSI is 6 to 9 digits.")
    status = _status()
    now = time.time()
    out = await run_in_threadpool(build_vessel, mmsi, now)
    out.update(status)
    return out


@router.get("/api/ports/{port_id}/board",
            summary="Port board: in port now, arrived and departed in 24 h, expected (inferred)")
async def port_board(port_id: str) -> dict:
    ident = port_id.strip()[:80]
    if not ident:
        raise HTTPException(status_code=422, detail="Give a port id, UN/LOCODE or name.")
    status = _status()
    idx = ports.get_index()
    if not idx.available:
        raise HTTPException(status_code=503, detail=ports.NO_CATALOG)
    out = await run_in_threadpool(ports.board, ident, time.time(), idx)
    if out is None:
        raise HTTPException(status_code=404,
                            detail=f"No port called \"{ident}\" in the World Port Index.")
    for key in ("in_port", "arrived_24h", "departed_24h", "expected"):
        out[f"{key}_count"] = len(out[key])
    out.update(status)
    return out
