import sys
import argparse
import requests

DEFAULT_URL = "http://localhost:8092/emergency/event"

SCENARIOS = {
    "fcusd": {
        "status": "start",
        "event_type": "earthquake",
        "title": "M7.0 Earthquake — FCUSD Region Epicenter",
        "description": "A major magnitude 7.0 earthquake struck the Folsom Cordova Unified School District region. Strong ground shaking was reported across Folsom and Rancho Cordova. Emergency protocols are activated for all FCUSD school campuses. Local response units are assessing structural integrity and coordinating student safety measures.",
        "center_lat": 38.6250,
        "center_lon": -121.2200,
        "diameter_miles": 20.0,
        "affected_population": 35000
    }
}


def main():
    parser = argparse.ArgumentParser(description="Simulate triggering an emergency event pipeline.")
    parser.add_argument("scenario", choices=["fcusd"], help="Pre-loaded scenario to run")
    parser.add_argument("--status", choices=["start", "update", "end"], default="start", help="Event lifecycle status")
    parser.add_argument("--url", default=DEFAULT_URL, help="Target API URL")
    args = parser.parse_args()

    scenario_data = SCENARIOS[args.scenario].copy()
    scenario_data["status"] = args.status

    print(f"Triggering pipeline for {args.scenario.upper()} scenario at {args.url}...")
    print(f"Title: {scenario_data['title']}")
    
    try:
        response = requests.post(args.url, json=scenario_data, timeout=10)
        response.raise_for_status()
        print("\nPipeline Trigger Response:")
        print(response.json())
        print("\nSuccess! Open the dashboard or poll /pipeline/status to track progress.")
    except Exception as e:
        print(f"\nError triggering pipeline: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
