# How it compares

[Back to the README](../README.md)

## How it compares

Checked on 2026-11-19 against the public sites and the open-source projects surveyed in [reference/COMPARISON.md](../reference/COMPARISON.md) (section 10 has the method and the evidence). Paid and closed products are compared from their own public material. The camera counts are from this project's own import on 2026-11-24, and a fresh import will give different ones.

| | Vantage | NASA Worldview / Eyes | CelesTrak SOCRATES | keeptrack.space | Paid SSA (LeoLabs, Slingshot, COMSPOC) |
| --- | --- | --- | --- | --- | --- |
| Full public catalog live in 3D | yes, worker SGP4, 33,000 objects | dozens of NASA missions | no globe | yes | yes |
| Collision probability methods | Foster, Chan, Alfano, Monte Carlo, with usage checks | none | one | a Pc per pair in its proximity-operations plugin (code read 2026-11-20); the method was not checked | yes, on their own covariances |
| Checked against NASA CARA reference cases | 2D Foster on 53 of 53 (29 flagged outside 2D validity), 11 of 11 Alfano, in CI | n/a | no | no | not published |
| CCSDS CDM | reads KVN and XML, writes KVN | no | download only | no | yes |
| Survives the primary catalog going down | yes: SatNOGS DB and COMSPOC Spacebook fallbacks, six-digit ids | n/a | n/a | no | own sensors |
| Dated satellite imagery and natural events | NASA GIBS with swipe compare, EONET | yes, the reference | no | no | no |
| Public cameras on the map | 194,219 (178,542 playable, 19,447 live video) | no | no | no | no |
| Aurora, space weather, sky view | OVATION oval, Kp and solar wind, stars and planets from any point | partial | no | partial | no |
| Weather and map tools | radar, animated wind, cyclones; distance, area, rings, profile, line of sight, MGRS and UTM | weather imagery layers; distance and area measuring | no | no | no |
| Mountains with summit forecasts | 12.2 million summits, each day scored GO, MARG or NO (a screen, not a go/no-go decision) | no | no | no | no |
| Assistant with typed tools | local model by default, plus MCP | no | no | no | not compared |
| Price and source | free, MIT | free, closed app | free | free, AGPL | paid, closed |

Against the OSINT world maps, checked the same day. ARGOS ATLAS is closed and freemium, so it is compared from its public feature list; the VIP layer it has (people linked to private jets and yachts) is left out of Vantage on purpose, as person tracking.

| | Vantage | ARGOS ATLAS |
| --- | --- | --- |
| Price and source | free, MIT, 3D globe included | 2D map free, 3D globe paid, closed |
| Public cameras | 194,219 (178,542 playable, 19,447 live video) | 200,000+ (18,838 live video) |
| Military aircraft, emergency squawks, sanctions match, dead reckoning | yes, plus GPS interference hexes | yes |
| Ships: AIS, dark ships, sanctions by IMO, strait monitors | yes, nine chokepoints, OFAC and UK lists | yes, OFAC |
| Front lines | Ukraine drawn daily since 2022-04-03; 13 more theatres as towns held | 16 drawn |
| Verified events and conflict history | GeoConfirmed; UCDP, 434,601 events since 1989 | GeoConfirmed; UCDP |
| Country cards, outbreaks, cyber, outages, convergence | yes | yes |
| Infrastructure | 174,861 sites and cables | about 93,000 sites and cables |
| Satellites, collision probability, sky view, aurora, summits, NASA imagery | yes | not on its feature list |

What Vantage cannot match is the data the paid products own: their radars and telescopes, orbit determination from raw observations, and operator ephemerides. A free tool downstream of public elements never has better states than its sources, and the [disclaimer](../README.md#what-it-is-not) applies.
