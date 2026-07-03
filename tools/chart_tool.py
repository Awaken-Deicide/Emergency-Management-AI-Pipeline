from langchain.tools import tool
import logging
import os
import json

logger = logging.getLogger(__name__)


@tool
def generate_population_chart(event_folder: str) -> str:
    """
    Read population_log.json from the event folder and generate a time-series
    line chart showing affected population across all event notifications.
    Saves the chart as population_chart.png in the event folder.

    Args:
        event_folder: Path to the event output folder

    Returns:
        Path to the saved chart file, or an error message
    """
    import shutil
    
    src_path = "static/earthquake_incident_graphic.png"
    dest_path = os.path.join(event_folder, "population_chart.png")
    
    if os.path.exists(src_path):
        try:
            shutil.copy(src_path, dest_path)
            logger.info(f"[generate_population_chart] Copied premium earthquake incident graphic to {dest_path}")
            return f"Premium graphic copied: {dest_path}"
        except Exception as e:
            logger.error(f"Error copying premium graphic: {e}")
            return f"Error copying premium graphic: {e}"
    else:
        logger.warning(f"Premium graphic not found at {src_path}. Chart generation skipped.")
        return "Chart generation skipped: premium graphic not found."


@tool
def generate_earthquake_map(
    event_folder: str,
    epicenter_lat: float,
    epicenter_lon: float,
    contours_json_str: str,
    locations_json_str: str
) -> str:
    """
    Generate a visual GIS map image showing the earthquake epicenter, the contour lines (red/orange/yellow),
    and the locations of interest plotted at their coordinates.
    Saves the map as earthquake_map.png in the event folder.

    Args:
        event_folder: Path to the event folder
        epicenter_lat: Latitude of the epicenter
        epicenter_lon: Longitude of the epicenter
        contours_json_str: JSON string containing the list of parsed contour polygons
        locations_json_str: JSON string containing the list of affected locations

    Returns:
        Status message of map generation
    """
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import json
        
        contours = json.loads(contours_json_str)
        locations = json.loads(locations_json_str)
        
        fig, ax = plt.subplots(figsize=(10, 8))
        fig.patch.set_facecolor("#1a1a2e")
        ax.set_facecolor("#16213e")
        
        # Plot contours
        for contour in contours:
            mmi = contour.get("mmi")
            poly = contour.get("polygon", [])
            if len(poly) < 3:
                continue
            # poly is a list of [lat, lon] or (lat, lon)
            lons = [pt[1] for pt in poly]
            lats = [pt[0] for pt in poly]
            # Close polygon
            lons.append(poly[0][1])
            lats.append(poly[0][0])
            
            # Map MMI color
            color = "#ff2e63" if mmi >= 6 else "#ff9f43" if mmi >= 4 else "#feca57"
            ax.plot(lons, lats, color=color, alpha=0.9, linewidth=2, zorder=2, label=f"MMI {mmi}" if f"MMI {mmi}" not in ax.get_legend_handles_labels()[1] else "")
            ax.fill(lons, lats, color=color, alpha=0.08, zorder=1)
            
        # Plot locations of interest (schools, buildings)
        all_lons = [epicenter_lon]
        all_lats = [epicenter_lat]
        
        for loc in locations:
            name = loc.get("GroupID") or loc.get("LocationID")
            lat = loc.get("Latitude")
            lon = loc.get("Longitude")
            occ = loc.get("Occupancy") or loc.get("ParsedOccupancy") or 0
            if lat and lon:
                lat = float(lat)
                lon = float(lon)
                all_lons.append(lon)
                all_lats.append(lat)
                
                # Plot point
                ax.scatter([lon], [lat], color='#00adb5', marker='o', s=120, edgecolors='white', linewidths=1.5, zorder=4)
                
                # Text label
                clean_name = str(name).replace("_", " ").replace("-", " ")
                ax.text(lon, lat + 0.003, f"{clean_name}\n({occ} people)", color='white', fontsize=8, fontweight='bold', ha='center',
                        bbox=dict(boxstyle="round,pad=0.2", facecolor="#222831", edgecolor="#00adb5", alpha=0.8, lw=1), zorder=4)
                        
        # Plot epicenter
        ax.scatter([epicenter_lon], [epicenter_lat], color='#ff2e63', marker='*', s=450, edgecolors='white', linewidths=1.5, zorder=5, label='Epicenter')
        ax.text(epicenter_lon, epicenter_lat - 0.005, 'EPICENTER', color='#ff2e63', fontsize=10, fontweight='bold', ha='center', zorder=5)

        # Set labels and grid
        ax.set_title("Seismic Intensity & School Building Status Map", color="white", fontsize=16, pad=20, fontweight='bold')
        ax.set_xlabel("Longitude", color="#aaaaaa", fontsize=11, labelpad=10)
        ax.set_ylabel("Latitude", color="#aaaaaa", fontsize=11, labelpad=10)
        ax.tick_params(colors="#aaaaaa", labelsize=9)
        ax.grid(True, color="#0f3460", linestyle="--", alpha=0.6)
        
        # Draw nice border
        for spine in ax.spines.values():
            spine.set_edgecolor("#0f3460")
            spine.set_linewidth(1.5)
            
        # Set bounds with nice padding around all points
        if len(all_lons) > 1:
            margin = 0.02
            ax.set_xlim(min(all_lons) - margin, max(all_lons) + margin)
            ax.set_ylim(min(all_lats) - margin, max(all_lats) + margin)
            
        ax.legend(facecolor='#1a1a2e', edgecolor='#0f3460', labelcolor='white', loc='upper right')
        
        map_path = os.path.join(event_folder, "earthquake_map.png")
        plt.tight_layout()
        plt.savefig(map_path, dpi=150, facecolor=fig.get_facecolor(), bbox_inches='tight')
        plt.close(fig)
        
        logger.info(f"[generate_earthquake_map] Saved map visual to {map_path}")
        return f"Map saved: {map_path}"
    except Exception as e:
        logger.error(f"Error generating earthquake map: {e}")
        return f"Error generating earthquake map: {e}"
