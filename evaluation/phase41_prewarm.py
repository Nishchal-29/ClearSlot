"""Discover or prewarm up to three real OpenAQ stations for a local venue."""

import argparse
import asyncio
import json
from pathlib import Path

from backend.app import build_services
from backend.config import load_settings
from backend.schemas import utc
from backend.spatial.geo import bounding_boxes,haversine
from backend.provider import ProviderError,select_sensors


async def run(args):
    config = load_settings()
    if args.db:
        config = config.model_copy(update={"sqlite_path":args.db})
    service = build_services(config)
    try:
        box = bounding_boxes(args.latitude,args.longitude,25)
        coords = args.latitude,args.longitude
        data = await service.provider.spatial_locations(box)
        candidates = []
        for place in data:
            if args.location_id and place.id not in args.location_id:
                continue
            if not place.coordinates or place.isMobile or not select_sensors(place.sensors).get("pm25"):
                continue
            lat,lon = place.coordinates.latitude,place.coordinates.longitude
            distance = haversine(*coords,lat,lon)
            if distance <=25 and service.model.applicable(lat,lon)[0]!="outside_coverage":
                candidates.append((distance,place.id,place))
        results = []
        for distance,ident,place in sorted(candidates)[:args.limit]:
            sensor = select_sensors(place.sensors)["pm25"]
            try:
                latest = (await service.provider.latest(ident)).get(sensor)
                age = (service.clock()-utc(latest)).total_seconds()/3600 if latest else None
                row = {"openaq_location":ident,"name":place.name,"distance_km":distance,
                       "latest_pm25":latest.isoformat() if latest else None,"observation_age_hours":age}
                if args.ingest and age is not None and age <= 6:
                    station = await service.register(place)
                    row["ingestion"] = await service.ingest_station(station.station_id)
                results.append(row)
            except ProviderError as error:
                results.append({"openaq_location":ident,"name":place.name,"error":error.code})
        return results
    finally:
        await service.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("latitude",type=float)
    parser.add_argument("longitude",type=float)
    parser.add_argument("--limit",type=int,choices=range(1,9),default=3)
    parser.add_argument("--ingest",action="store_true")
    parser.add_argument("--location-id",type=int,action="append")
    parser.add_argument("--db",type=Path)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    if args.ingest and args.limit>3:
        parser.error("Ingestion prewarming is capped at three stations")
    result=json.dumps(asyncio.run(run(args)),indent=2,ensure_ascii=True)
    if args.output:
        args.output.write_text(result,encoding="utf-8")
    print(result)


if __name__=="__main__":
    main()
