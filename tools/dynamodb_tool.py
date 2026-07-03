import os
import time
import logging
import xml.etree.ElementTree as ET
import boto3
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone
from config.settings import settings

logger = logging.getLogger(__name__)

# Sample message XML template provided by the user
MESSAGE_XML_TEMPLATE = """<event_message alg_vers="1.0.0 2018-02-23" category="test" instance="eew-ci-ext1" message_type="new" orig_sys="EEWScenario" ref_id="0" ref_src="" timestamp="{timestamp_placeholder}" version="0">

  <core_info id="18471_1952_KernCounty_M7.3">
    <mag units="Mw">{magnitude_placeholder}</mag>
    <mag_uncer units="Mw">1.0000</mag_uncer>
    <lat units="deg">{latitude_placeholder}</lat>
    <lat_uncer units="deg">0.5000</lat_uncer>
    <lon units="deg">{longitude_placeholder}</lon>
    <lon_uncer units="deg">0.5000</lon_uncer>
    <depth units="km">{depth_placeholder}</depth>
    <depth_uncer units="km">50.0000</depth_uncer>
    <orig_time units="UTC">{orig_time_placeholder}</orig_time>
    <orig_time_uncer units="sec">20.0000</orig_time_uncer>
    <likelihood>1.0000</likelihood>
    <num_stations>0</num_stations>
  </core_info>

  <contributors>
    <contributor alg_instance="-" alg_name="dm" alg_version="-" category="test" event_id="1952_KernCounty_M7.3" version="0" />
  </contributors>

  <gm_info>
    <gmcontour_pred number="7">
      <contour>
        <MMI units="">2.0000</MMI>
        <PGA units="cm/s/s">2.8480</PGA>
        <PGV units="cm/s">0.2154</PGV>
        <polygon number="8">43.2904,-121.9724 41.8196,-117.6779 38.3843,-116.1591 35.0871,-118.0174 33.7556,-121.9724 35.0871,-125.9273 38.3843,-127.7857 41.8195,-126.2668 43.2904,-121.9724</polygon>
      </contour>
      <contour>
        <MMI units="">3.0000</MMI>
        <PGA units="cm/s/s">8.1113</PGA>
        <PGV units="cm/s">0.6449</PGV>
        <polygon number="8">41.7701,-121.9724 40.7853,-119.0877 38.4586,-118.0105 36.1962,-119.2451 35.2759,-121.9724 36.1962,-124.6996 38.4586,-125.9343 40.7852,-124.8569 41.7701,-121.9724</polygon>
      </contour>
      <contour>
        <MMI units="">4.0000</MMI>
        <PGA units="cm/s/s">23.1013</PGA>
        <PGV units="cm/s">1.9307</PGV>
        <polygon number="8">40.4200,-121.9724 39.8531,-120.3075 38.5010,-119.6569 37.1709,-120.3611 36.6260,-121.9724 37.1709,-123.5836 38.5010,-124.2878 39.8530,-123.6372 40.4200,-121.9724</polygon>
      </contour>
      <contour>
        <MMI units="">5.0000</MMI>
        <PGA units="cm/s/s">65.7933</PGA>
        <PGV units="cm/s">5.7797</PGV>
        <polygon number="8">39.3607,-121.9724 39.1132,-121.2439 38.5187,-120.9497 37.9285,-121.2544 37.6853,-121.9724 37.9285,-122.6903 38.5187,-122.9950 39.1132,-122.7007 39.3607,-121.9724</polygon>
      </contour>
      <contour>
        <MMI units="">6.0000</MMI>
        <PGA units="cm/s/s">123.8500</PGA>
        <PGV units="cm/s">11.2687</PGV>
        <polygon number="8">38.9326,-121.9724 38.8121,-121.6175 38.5220,-121.4723 38.2328,-121.6200 38.1134,-121.9724 38.2328,-122.3247 38.5220,-122.4724 38.8121,-122.3273 38.9326,-121.9724</polygon>
      </contour>
      <contour>
        <MMI units="">7.0000</MMI>
        <PGA units="cm/s/s">232.3380</PGA>
        <PGV units="cm/s">21.8805</PGV>
        <polygon number="8">38.6747,-121.9724 38.6302,-121.8413 38.5229,-121.7871 38.4157,-121.8415 38.3713,-121.9724 38.4157,-122.1031 38.5229,-122.1576 38.6302,-122.1034 38.6747,-121.9724</polygon>
      </contour>
      <contour>
        <MMI units="">8.0000</MMI>
        <PGA units="cm/s/s">435.8572</PGA>
        <PGV units="cm/s">42.4856</PGV>
        <polygon number="8">38.5594,-121.9724 38.5488,-121.9408 38.5230,-121.9279 38.4972,-121.9410 38.4866,-121.9724 38.4972,-122.0037 38.5230,-122.0169 38.5488,-122.0038 38.5594,-121.9724</polygon>
      </contour>
    </gmcontour_pred>
  </gm_info>

</event_message>"""


def get_dynamodb_resource():
    """
    Initialize and return the boto3 DynamoDB resource.
    """
    aws_access_key = settings.AWS_ACCESS_KEY_ID
    aws_secret_key = settings.AWS_SECRET_ACCESS_KEY
    aws_region = settings.AWS_DEFAULT_REGION

    if not aws_access_key or not aws_secret_key:
        logger.warning("AWS credentials not found in settings/environment.")
        return None

    try:
        from botocore.config import Config
        db_config = Config(
            connect_timeout=2,
            read_timeout=2,
            retries={'max_attempts': 1}
        )
        session = boto3.Session(
            aws_access_key_id=aws_access_key,
            aws_secret_access_key=aws_secret_key,
            region_name=aws_region
        )
        return session.resource('dynamodb', config=db_config)
    except Exception as e:
        logger.error(f"Error initializing DynamoDB resource: {e}")
        return None


def write_simulated_earthquake(
    latitude: float,
    longitude: float,
    magnitude: float,
    depth: float,
    timestamp: str,
    topic: str = "eew/test_Glocol_ShakeAlert5/gm-contour/data"
) -> bool:
    """
    Write a simulated earthquake record to the ShakeAlert_MQTT_Capture table.
    """
    db = get_dynamodb_resource()
    if not db:
        logger.error("DynamoDB is not configured. Cannot write simulated event.")
        return False

    table_name = settings.DYNAMODB_TABLE_NAME
    table = db.Table(table_name)

    logger.info(f"Writing simulated M{magnitude} event to table {table_name}...")

    # Format values for XML message
    formatted_xml = MESSAGE_XML_TEMPLATE.format(
        timestamp_placeholder=timestamp,
        magnitude_placeholder=f"{magnitude:.4f}",
        latitude_placeholder=f"{latitude:.5f}",
        longitude_placeholder=f"{longitude:.5f}",
        depth_placeholder=f"{depth:.4f}",
        orig_time_placeholder=timestamp
    )

    item = {
        "Topic": topic,
        "OrigTime": timestamp,
        "Version": "0",
        "Depth": f"{depth:.4f}",
        "Latitude": f"{latitude:.5f}",
        "Longitude": f"{longitude:.5f}",
        "Magnitude": str(magnitude),
        "Message": formatted_xml
    }

    try:
        table.put_item(Item=item)
        logger.info(f"Successfully wrote simulated event to DynamoDB for OrigTime {timestamp}.")
        return True, formatted_xml
    except Exception as e:
        logger.error(f"Error writing simulated event to DynamoDB: {e}")
        return False, formatted_xml


def poll_for_occupancy_xml(
    topic: str,
    orig_time: str,
    max_wait_seconds: int = 5
) -> Optional[str]:
    """
    Poll the DynamoDB record for the OccupancyXML (or occupancyXML) attribute.
    """
    db = get_dynamodb_resource()
    if not db:
        logger.warning("DynamoDB not configured. Cannot poll.")
        return None

    table_name = settings.DYNAMODB_TABLE_NAME
    table = db.Table(table_name)

    logger.info(f"Polling table {table_name} for updated record with keys: Topic={topic}, OrigTime={orig_time}...")
    start_time = time.time()

    while (time.time() - start_time) < max_wait_seconds:
        try:
            response = table.get_item(Key={"Topic": topic, "OrigTime": orig_time})
            item = response.get("Item")
            if item:
                # Check both capitalizations
                occ_xml = item.get("OccupancyXML") or item.get("occupancyXML")
                if occ_xml:
                    logger.info("Found OccupancyXML in DynamoDB record!")
                    return occ_xml
            time.sleep(1.0)
        except Exception as e:
            logger.error(f"Error polling DynamoDB: {e}")
            time.sleep(1.0)

    logger.warning(f"Timeout reached: OccupancyXML was not populated within {max_wait_seconds} seconds.")
    return None


def parse_occupancy_xml(xml_content: str) -> List[Dict[str, Any]]:
    """
    Parse the occupancy XML string and extract location information.
    """
    logger.info("Parsing OccupancyXML...")
    locations = []
    
    if not xml_content or not xml_content.strip():
        return locations

    try:
        # Wrap or strip if necessary, handles malformed namespaces or root tags
        root = ET.fromstring(xml_content)
        
        # Look for mmi_block elements
        for block in root.findall(".//mmi_block"):
            mmi_level = block.get("level")
            # If level is "null", skip
            if mmi_level == "null":
                continue
                
            # Properties/Locations inside mmi_block
            for prop in block.findall(".//property"):
                loc_id = prop.get("id") or prop.get("LocationID")
                name = prop.get("name") or prop.get("Name")
                lat = prop.get("lat") or prop.get("Latitude")
                lon = prop.get("lon") or prop.get("Longitude")
                mmi = prop.get("mmi") or prop.get("level") or mmi_level
                
                # Try reading N or occupancy
                occ = prop.get("occupancy") or prop.get("N") or prop.get("count")
                # Try reading M or max_occupancy
                max_occ = prop.get("max_occupancy") or prop.get("M") or prop.get("capacity")
                # Try reading percentage O
                percentage = prop.get("O") or prop.get("occupancy_percentage")

                # Parse float values
                parsed_lat = None
                parsed_lon = None
                if lat:
                    try:
                        parsed_lat = float(lat)
                    except ValueError:
                        pass
                if lon:
                    try:
                        parsed_lon = float(lon)
                    except ValueError:
                        pass

                locations.append({
                    "LocationID": loc_id,
                    "Name": name,
                    "Latitude": parsed_lat,
                    "Longitude": parsed_lon,
                    "MMI": mmi,
                    "Occupancy": occ,
                    "MaxOccupancy": max_occ,
                    "Percentage": percentage
                })
                
    except Exception as e:
        logger.error(f"Error parsing OccupancyXML XML structure: {e}")
        # Regex fallback parser for safety
        import re
        try:
            properties = re.findall(r'<property\s+([^>]+)/>', xml_content)
            for prop_attrs in properties:
                attrs = dict(re.findall(r'(\w+)="([^"]*)"', prop_attrs))
                loc_id = attrs.get("id") or attrs.get("LocationID")
                name = attrs.get("name") or attrs.get("Name")
                lat_str = attrs.get("lat") or attrs.get("Latitude")
                lon_str = attrs.get("lon") or attrs.get("Longitude")
                mmi = attrs.get("mmi") or attrs.get("level")
                occ = attrs.get("occupancy") or attrs.get("N")
                max_occ = attrs.get("max_occupancy") or attrs.get("M")
                percentage = attrs.get("O")
                
                locations.append({
                    "LocationID": loc_id,
                    "Name": name,
                    "Latitude": float(lat_str) if lat_str else None,
                    "Longitude": float(lon_str) if lon_str else None,
                    "MMI": mmi,
                    "Occupancy": occ,
                    "MaxOccupancy": max_occ,
                    "Percentage": percentage
                })
        except Exception as ex:
            logger.error(f"Regex XML parser fallback also failed: {ex}")

    logger.info(f"Extracted {len(locations)} locations from OccupancyXML.")
    return locations


def is_point_in_polygon(x: float, y: float, poly: List[tuple[float, float]]) -> bool:
    """
    Check if a point (x, y) is inside a polygon using ray casting.
    x is latitude, y is longitude.
    """
    n = len(poly)
    if n < 3:
        return False
    inside = False
    p1x, p1y = poly[0]
    for i in range(n + 1):
        p2x, p2y = poly[i % n]
        if y > min(p1y, p2y):
            if y <= max(p1y, p2y):
                if x <= max(p1x, p2x):
                    if p1y != p2y:
                        xinters = (y - p1y) * (p2x - p1x) / (p2y - p1y) + p1x
                    if p1x == p2x or x <= xinters:
                        inside = not inside
        p1x, p1y = p2x, p2y
    return inside


def parse_mmi_contours(message_xml: str) -> List[Dict[str, Any]]:
    """
    Parse CAP message XML and extract all MMI contours and polygons.
    """
    contours = []
    if not message_xml or not message_xml.strip():
        return contours

    try:
        # Simple regex-based contour parser to avoid ET parser namespace errors
        import re
        contour_blocks = re.findall(r'<contour>(.*?)</contour>', message_xml, re.DOTALL)
        for block in contour_blocks:
            mmi_match = re.search(r'<MMI[^>]*>([^<]+)</MMI>', block)
            polygon_match = re.search(r'<polygon[^>]*>([^<]+)</polygon>', block)
            if mmi_match and polygon_match:
                try:
                    mmi_val = float(mmi_match.group(1).strip())
                    poly_str = polygon_match.group(1).strip()
                    
                    # Parse polygon coordinates: "lat,lon lat,lon ..."
                    poly_coords = []
                    for token in poly_str.split():
                        lat_lon = token.split(',')
                        if len(lat_lon) == 2:
                            poly_coords.append((float(lat_lon[0]), float(lat_lon[1])))
                            
                    if poly_coords:
                        contours.append({
                            "mmi": mmi_val,
                            "polygon": poly_coords
                        })
                except Exception as e:
                    logger.error(f"Error parsing single contour block: {e}")
    except Exception as e:
        logger.error(f"Error parsing MMI contours: {e}")
        
    logger.info(f"Parsed {len(contours)} MMI contour polygons from XML.")
    return contours


def determine_mmi_for_point(lat: float, lon: float, contours: List[Dict[str, Any]]) -> Optional[float]:
    """
    Determine the MMI intensity for a coordinate point based on the parsed contours.
    Returns the maximum MMI contour that contains the point.
    """
    mmi_found = None
    for contour in contours:
        mmi = contour["mmi"]
        poly = contour["polygon"]
        if is_point_in_polygon(lat, lon, poly):
            if mmi_found is None or mmi > mmi_found:
                mmi_found = mmi
    return mmi_found
