#!/usr/bin/env python3
"""
EMO AI Live Alert Trigger Daemon
Polls Indian NDMA (Sachet) RSS/CAP feed and USGS GeoJSON feed,
parsing coordinates and forwarding new alerts to the EMO FastAPI event endpoint.
Also provides documentation and standard integration paths for FEMA IPAWS CAP feeds.
"""

import os
import sys
import time
import json
import math
import argparse
import logging
import xml.etree.ElementTree as ET
import requests
from dotenv import load_dotenv

# Setup paths and environment
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, ".env"))

# Logging configuration
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(os.path.join(BASE_DIR, "alert_trigger.log"), encoding="utf-8")
    ]
)
logger = logging.getLogger("AlertTrigger")

CACHE_FILE = os.path.join(BASE_DIR, "processed_alerts.json")
API_URL = "http://localhost:8092/emergency/event"

# Default values
SACHET_RSS_URL = "https://sachet.ndma.gov.in/cap_public_website/rss/rss_india.xml"
USGS_GEOJSON_URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson"


def load_processed_cache():
    """Load list of processed alert IDs from local JSON cache."""
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return set(data)
        except Exception as e:
            logger.error(f"Error loading processed cache: {e}")
    return set()


def save_processed_cache(cache_set):
    """Save processed alert IDs to local JSON cache."""
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(list(cache_set), f, indent=2)
    except Exception as e:
        logger.error(f"Error saving processed cache: {e}")


def haversine_distance(lat1, lon1, lat2, lon2):
    """Calculate distance in miles between two coordinates."""
    R = 3958.8  # Radius of Earth in miles
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2 + 
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2)
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c


def get_namespace_tag(tag_name):
    """Match xml tag while ignoring XML namespace prefixes."""
    return f"{{*}}{tag_name}"


def map_event_type(event_name):
    """Map alert event names to EMO event_type enums."""
    name_lower = event_name.lower()
    if any(k in name_lower for k in ["earthquake", "seismic", "tremor"]):
        return "earthquake"
    elif any(k in name_lower for k in ["tsunami", "tidal wave"]):
        return "tsunami"
    elif any(k in name_lower for k in ["fire", "bushfire", "wildfire", "forest fire"]):
        return "fire"
    elif any(k in name_lower for k in ["tornado", "cyclone", "hurricane", "typhoon", "wind", "storm", "gale"]):
        return "tornado"
    elif any(k in name_lower for k in ["flood", "rain", "precipitation", "thunderstorm", "landslide", "mudslide"]):
        return "flood"
    else:
        return "other"


def trigger_emo_pipeline(payload, dry_run=False):
    """Post parsed event alert to EMO FastAPI server."""
    if dry_run:
        logger.info(f"[DRY RUN] Event parsed successfully. Payload:\n{json.dumps(payload, indent=2)}")
        return True

    logger.info(f"Triggering pipeline for: {payload['title']}")
    try:
        response = requests.post(API_URL, json=payload, timeout=20)
        if response.status_code in [200, 202]:
            logger.info(f"Successfully triggered pipeline. Server response: {response.json()}")
            return True
        else:
            logger.error(f"Failed to trigger pipeline. Status: {response.status_code}, Body: {response.text}")
    except Exception as e:
        logger.error(f"Error sending request to FastAPI: {e}")
    return False


def poll_sachet_ndma(processed_set, dry_run=False):
    """Fetch and parse India Sachet RSS and CAP XML files."""
    logger.info(f"Polling India Sachet RSS: {SACHET_RSS_URL}")
    try:
        response = requests.get(SACHET_RSS_URL, timeout=15)
        if response.status_code != 200:
            logger.warning(f"Sachet RSS returned status code {response.status_code}")
            return

        # Parse RSS Feed
        root = ET.fromstring(response.content)
        items = root.findall(".//item")
        logger.info(f"Found {len(items)} items in Sachet feed.")

        for item in items:
            guid = item.find("guid").text if item.find("guid") is not None else None
            cap_link = item.find("link").text if item.find("link") is not None else None
            
            if not cap_link:
                continue
                
            # If GUID not present, generate one from the CAP Link
            if not guid:
                guid = cap_link.split("identifier=")[-1] if "identifier=" in cap_link else cap_link

            if guid in processed_set:
                continue

            logger.info(f"Processing new India Sachet alert (GUID: {guid}) from link: {cap_link}")
            
            # Fetch CAP XML details
            try:
                cap_response = requests.get(cap_link, timeout=15)
                if cap_response.status_code != 200:
                    logger.warning(f"Could not fetch CAP XML details for {guid}")
                    continue
                
                # Parse Oasis CAP XML
                cap_root = ET.fromstring(cap_response.content)
                
                # Read key values ignoring namespace prefixes
                sent_time = cap_root.find(f".//{get_namespace_tag('sent')}")
                sent_time = sent_time.text if sent_time is not None else ""
                
                info = cap_root.find(f".//{get_namespace_tag('info')}")
                if info is None:
                    logger.warning(f"No <info> section in CAP XML for {guid}")
                    continue
                
                event = info.find(f".//{get_namespace_tag('event')}")
                event = event.text if event is not None else "Unknown Event"
                
                severity = info.find(f".//{get_namespace_tag('severity')}")
                severity = severity.text if severity is not None else "Unknown"
                
                headline = info.find(f".//{get_namespace_tag('headline')}")
                headline = headline.text if headline is not None else ""
                
                description = info.find(f".//{get_namespace_tag('description')}")
                description = description.text if description is not None else ""
                
                instruction = info.find(f".//{get_namespace_tag('instruction')}")
                instruction = instruction.text if instruction is not None else ""
                
                area = info.find(f".//{get_namespace_tag('area')}")
                area_desc = ""
                if area is not None:
                    area_desc_el = area.find(f".//{get_namespace_tag('areaDesc')}")
                    area_desc = area_desc_el.text if area_desc_el is not None else ""
                
                # Fetch polygon URL if present in parameter
                polygon_url = None
                parameters = info.findall(f".//{get_namespace_tag('parameter')}")
                for param in parameters:
                    val_name = param.find(f".//{get_namespace_tag('valueName')}")
                    val = param.find(f".//{get_namespace_tag('value')}")
                    if val_name is not None and val is not None and "Polygon URL" in val_name.text:
                        polygon_url = val.text
                        break
                
                # Resolve coordinates
                center_lat, center_lon = 20.5937, 78.9629 # Default center of India
                diameter_miles = 15.0
                
                if polygon_url:
                    logger.info(f"Fetching Polygon XML: {polygon_url}")
                    poly_response = requests.get(polygon_url, timeout=15)
                    if poly_response.status_code == 200:
                        poly_root = ET.fromstring(poly_response.content)
                        polygons = poly_root.findall(".//polygon")
                        
                        lats = []
                        lons = []
                        for poly in polygons:
                            if poly.text:
                                points = poly.text.strip().split()
                                for pt in points:
                                    parts = pt.split(',')
                                    if len(parts) == 2:
                                        try:
                                            lats.append(float(parts[0]))
                                            lons.append(float(parts[1]))
                                        except ValueError:
                                            pass
                        if lats and lons:
                            center_lat = sum(lats) / len(lats)
                            center_lon = sum(lons) / len(lons)
                            
                            # Estimate diameter (max distance between polygon vertices)
                            max_dist = 0
                            for i in range(len(lats)):
                                for j in range(i+1, len(lats)):
                                    dist = haversine_distance(lats[i], lons[i], lats[j], lons[j])
                                    if dist > max_dist:
                                        max_dist = dist
                            diameter_miles = max(10.0, max_dist)
                            logger.info(f"Calculated Polygon Center: {center_lat:.4f}, {center_lon:.4f} (Diameter: {diameter_miles:.1f} miles)")
                
                # Formulate pipeline request payload
                payload = {
                    "status": "start",
                    "timestamp": sent_time or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "event_type": map_event_type(event),
                    "center_lat": round(center_lat, 4),
                    "center_lon": round(center_lon, 4),
                    "diameter_miles": round(diameter_miles, 1),
                    "affected_population": 75000,  # Estimated population default
                    "title": headline or f"{severity} {event} Alert — {area_desc}",
                    "description": f"ALERT EVENT: {event}.\nSEVERITY: {severity}.\nLOCATION: {area_desc}.\nDETAILS: {headline or description}\nINSTRUCTIONS: {instruction}"
                }
                
                if trigger_emo_pipeline(payload, dry_run):
                    processed_set.add(guid)
                    if not dry_run:
                        save_processed_cache(processed_set)
                        
            except Exception as e:
                logger.error(f"Error parsing CAP XML {cap_link}: {e}", exc_info=True)

    except Exception as e:
        logger.error(f"Error polling Sachet NDMA feed: {e}")


def poll_usgs_earthquakes(processed_set, min_magnitude=4.5, dry_run=False):
    """Fetch and parse USGS past-hour earthquakes GeoJSON."""
    logger.info(f"Polling USGS Earthquakes (min magnitude {min_magnitude}): {USGS_GEOJSON_URL}")
    try:
        response = requests.get(USGS_GEOJSON_URL, timeout=15)
        if response.status_code != 200:
            logger.warning(f"USGS feed returned status code {response.status_code}")
            return

        geojson = response.json()
        features = geojson.get("features", [])
        logger.info(f"Found {len(features)} earthquake events in USGS past-hour feed.")

        for feature in features:
            props = feature.get("properties", {})
            geom = feature.get("geometry", {})
            event_id = feature.get("id") or props.get("code")
            
            if not event_id:
                continue

            # Filters
            magnitude = props.get("mag")
            if magnitude is None or magnitude < min_magnitude:
                continue

            if event_id in processed_set:
                continue

            place = props.get("place") or "Unknown Location"
            time_epoch_ms = props.get("time")
            event_time = (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time_epoch_ms / 1000.0))
                          if time_epoch_ms else time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
            
            coords = geom.get("coordinates", [])
            if len(coords) < 2:
                logger.warning(f"USGS event {event_id} has invalid coordinates: {coords}")
                continue
                
            lon, lat = coords[0], coords[1]
            depth_km = coords[2] if len(coords) > 2 else 0.0

            logger.info(f"Processing new USGS earthquake: M{magnitude} near {place} (ID: {event_id})")

            # Estimate affected area size and population based on magnitude
            # Exponentially scale estimated affected area size and population
            diameter_miles = max(10.0, (magnitude - 4.0) * 15.0)
            affected_pop = int((10 ** (magnitude - 2.0)) * 5)

            payload = {
                "status": "start",
                "timestamp": event_time,
                "event_type": "earthquake",
                "center_lat": round(lat, 4),
                "center_lon": round(lon, 4),
                "diameter_miles": round(diameter_miles, 1),
                "affected_population": affected_pop,
                "title": f"M{magnitude} Earthquake — {place}",
                "description": f"A magnitude {magnitude} earthquake occurred at a depth of {depth_km} kilometers. Epicenter location: {place} (latitude: {lat}, longitude: {lon})."
            }

            if trigger_emo_pipeline(payload, dry_run):
                processed_set.add(event_id)
                if not dry_run:
                    save_processed_cache(processed_set)

    except Exception as e:
        logger.error(f"Error polling USGS Earthquakes: {e}")


def parse_fema_cap_xml(xml_content):
    """
    FEMA IPAWS CAP 1.2 XML Parser Reference Implementation.
    FEMA IPAWS feeds output standard CAP XML. Since the structure is identical to
    what we parsed in the Sachet feed, we implement the handler here as a reference
    so the user can immediately plug in their approved FEMA feed credentials.
    """
    try:
        cap_root = ET.fromstring(xml_content)
        
        sent_time = cap_root.find(f".//{get_namespace_tag('sent')}")
        sent_time = sent_time.text if sent_time is not None else ""
        
        info = cap_root.find(f".//{get_namespace_tag('info')}")
        if info is None:
            return None
            
        event = info.find(f".//{get_namespace_tag('event')}")
        event = event.text if event is not None else "Unknown IPAWS Event"
        
        severity = info.find(f".//{get_namespace_tag('severity')}")
        severity = severity.text if severity is not None else "Unknown"
        
        headline = info.find(f".//{get_namespace_tag('headline')}")
        headline = headline.text if headline is not None else ""
        
        description = info.find(f".//{get_namespace_tag('description')}")
        description = description.text if description is not None else ""
        
        area = info.find(f".//{get_namespace_tag('area')}")
        area_desc = ""
        polygon_text = ""
        if area is not None:
            area_desc_el = area.find(f".//{get_namespace_tag('areaDesc')}")
            area_desc = area_desc_el.text if area_desc_el is not None else ""
            
            polygon_el = area.find(f".//{get_namespace_tag('polygon')}")
            if polygon_el is not None and polygon_el.text:
                polygon_text = polygon_el.text.strip()
                
        center_lat, center_lon = 39.8283, -98.5795 # Default center of US
        diameter_miles = 15.0
        
        if polygon_text:
            lats = []
            lons = []
            # CAP polygons are usually space-separated coordinate lists
            points = polygon_text.split()
            for pt in points:
                parts = pt.split(',')
                if len(parts) == 2:
                    try:
                        lats.append(float(parts[0]))
                        lons.append(float(parts[1]))
                    except ValueError:
                        pass
            if lats and lons:
                center_lat = sum(lats) / len(lats)
                center_lon = sum(lons) / len(lons)
                max_dist = 0
                for i in range(len(lats)):
                    for j in range(i+1, len(lats)):
                        dist = haversine_distance(lats[i], lons[i], lats[j], lons[j])
                        if dist > max_dist:
                            max_dist = dist
                diameter_miles = max(10.0, max_dist)
                
        return {
            "status": "start",
            "timestamp": sent_time,
            "event_type": map_event_type(event),
            "center_lat": round(center_lat, 4),
            "center_lon": round(center_lon, 4),
            "diameter_miles": round(diameter_miles, 1),
            "affected_population": 100000,
            "title": headline or f"FEMA IPAWS Alert: {event} in {area_desc}",
            "description": f"FEMA IPAWS Event: {event}.\nSeverity: {severity}.\nArea: {area_desc}.\nDescription: {description}"
        }
    except Exception as e:
        logger.error(f"Error parsing FEMA CAP XML reference structure: {e}")
        return None


def main():
    parser = argparse.ArgumentParser(description="EMO AI Real-Time Alert Trigger System")
    parser.add_argument("--dry-run", action="store_true", help="Parse feeds without posting triggers to server")
    parser.add_argument("--once", action="store_true", help="Run once and exit instead of loop daemon")
    parser.add_argument("--interval", type=int, default=60, help="Polling interval in seconds (default: 60)")
    parser.add_argument("--min-mag", type=float, default=4.5, help="USGS minimum earthquake magnitude (default: 4.5)")
    args = parser.parse_args()

    logger.info("Initializing Live Alert Trigger System...")
    if args.dry_run:
        logger.info("Running in DRY RUN mode (triggers will not be sent to local FastAPI server).")

    processed_alerts = load_processed_cache()
    logger.info(f"Loaded {len(processed_alerts)} processed alert IDs from cache.")

    try:
        while True:
            # Poll Sachet NDMA
            logger.info("--- Polling India Sachet Feed ---")
            poll_sachet_ndma(processed_alerts, dry_run=args.dry_run)

            # Poll USGS
            logger.info("--- Polling USGS Feed ---")
            poll_usgs_earthquakes(processed_alerts, min_magnitude=args.min_mag, dry_run=args.dry_run)

            if args.once:
                logger.info("Executed successfully in single-run mode. Exiting.")
                break

            logger.info(f"Sleeping for {args.interval} seconds...")
            time.sleep(args.interval)

    except KeyboardInterrupt:
        logger.info("Alert trigger daemon stopped by keyboard interrupt.")
    except Exception as e:
        logger.critical(f"Critical error in trigger system daemon: {e}", exc_info=True)


if __name__ == "__main__":
    main()
