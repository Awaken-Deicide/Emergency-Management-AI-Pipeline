import os
import re
import json
import time
import logging
import requests
from typing import Optional
from langchain.tools import tool
from config.settings import settings

logger = logging.getLogger(__name__)

# Map speakers to HeyGen Avatars & Voices
# Note: These IDs are based on standard HeyGen public avatars & voices.
SPEAKER_MAP = {
    "anchor": {
        "avatar_id": "Daisy-insuit-20220818",
        "avatar_style": "normal",
        "voice_id": "f8c69e517f424cafaecde32dde57096b"  # Allison (English)
    },
    "bob": {
        "avatar_id": "Tyler-insuit-20220721",
        "avatar_style": "normal",
        "voice_id": "d2f4f24783d04e22ab49ee8fdc3715e0"  # Chill Brian (English)
    },
    "dr. robert hendricks": {
        "avatar_id": "Tyler-insuit-20220721",
        "avatar_style": "normal",
        "voice_id": "d2f4f24783d04e22ab49ee8fdc3715e0"
    },
    "dr. hendricks": {
        "avatar_id": "Tyler-insuit-20220721",
        "avatar_style": "normal",
        "voice_id": "d2f4f24783d04e22ab49ee8fdc3715e0"
    },
    "seismologist": {
        "avatar_id": "Tyler-insuit-20220721",
        "avatar_style": "normal",
        "voice_id": "d2f4f24783d04e22ab49ee8fdc3715e0"
    }
}

DEFAULT_SPEAKER = {
    "avatar_id": "Daisy-insuit-20220818",
    "avatar_style": "normal",
    "voice_id": "f8c69e517f424cafaecde32dde57096b"
}


def upload_heygen_asset(api_key: str, file_path: str) -> Optional[str]:
    """
    Upload a local image file to HeyGen's asset manager.
    Tries v3 assets endpoint first, then falls back to v1.
    """
    import requests
    headers = {
        "X-Api-Key": api_key
    }
    # 1. Try v3 assets endpoint
    try:
        url = "https://api.heygen.com/v3/assets"
        with open(file_path, "rb") as f:
            files = {"file": f}
            resp = requests.post(url, headers=headers, files=files, timeout=30)
            if resp.ok:
                res_data = resp.json()
                asset_id = res_data.get("data", {}).get("id") or res_data.get("data", {}).get("asset_id")
                if asset_id:
                    logger.info(f"Successfully uploaded asset to HeyGen (v3). ID: {asset_id}")
                    return asset_id
            logger.warning(f"HeyGen v3 asset upload failed: {resp.status_code} - {resp.text}")
    except Exception as e:
        logger.warning(f"Error uploading via v3 assets: {e}")

    # 2. Try v1 asset endpoint as fallback
    try:
        url = "https://api.heygen.com/v1/asset"
        with open(file_path, "rb") as f:
            files = {"file": f}
            resp = requests.post(url, headers=headers, files=files, timeout=30)
            if resp.ok:
                res_data = resp.json()
                asset_id = res_data.get("data", {}).get("asset_id") or res_data.get("data", {}).get("id")
                if asset_id:
                    logger.info(f"Successfully uploaded asset to HeyGen (v1). ID: {asset_id}")
                    return asset_id
            logger.error(f"HeyGen v1 asset upload failed: {resp.status_code} - {resp.text}")
    except Exception as e:
        logger.error(f"Error uploading via v1 asset: {e}")

    return None


def parse_script_to_scenes(script_text: str):
    """
    Parse a broadcast_script.md into speaker-speech segments.
    """
    # Look for lines starting with ** SPEAKER: name **
    pattern = re.compile(r'\*\*\s*SPEAKER:\s*([^*]+?)\s*\*\*')
    parts = pattern.split(script_text)

    scenes = []
    if len(parts) >= 3:
        for i in range(1, len(parts), 2):
            speaker_raw = parts[i].strip()
            speech_text = parts[i+1].strip()

            # Clean stage directions like [PAUSE]
            speech_cleaned = re.sub(r'\[.*?\]', '', speech_text).strip()
            # Clean markdown
            speech_cleaned = speech_cleaned.replace('*', '').replace('_', '')

            if speech_cleaned:
                scenes.append((speaker_raw, speech_cleaned))
    return scenes


@tool
def generate_heygen_video(event_folder: str) -> str:
    """
    Parse the broadcast_script.md in the event folder and generate an AI avatar video
    using the HeyGen API. In dry run mode, it creates a mock video description.
    In live mode, it initiates generation, polls status, and downloads the MP4.

    Args:
        event_folder: The output folder of the event containing broadcast_script.md

    Returns:
        Status message of the video generation.
    """
    script_path = os.path.join(event_folder, "broadcast_script.md")
    if not os.path.exists(script_path):
        return f"Error: broadcast_script.md not found at {script_path}"

    try:
        with open(script_path, "r", encoding="utf-8") as f:
            script_text = f.read()
    except Exception as e:
        return f"Error reading broadcast_script.md: {e}"

    scenes = parse_script_to_scenes(script_text)
    if not scenes:
        return "Warning: Could not parse any speaker sections from the script. Video generation skipped."

    # DRY RUN MODE
    if settings.DRY_RUN:
        mock_info = {
            "status": "completed",
            "message": "DRY RUN MODE: HeyGen API video generation skipped.",
            "scenes_processed": len(scenes),
            "scenes": [
                {
                    "speaker": speaker,
                    "text_preview": text[:60] + "..." if len(text) > 60 else text,
                    "avatar_id": SPEAKER_MAP.get(speaker.lower(), DEFAULT_SPEAKER)["avatar_id"]
                }
                for speaker, text in scenes
            ],
            "video_file": "broadcast_video.mp4 (mock)",
            "video_url": "https://example.com/mock-heygen-video.mp4"
        }
        mock_path = os.path.join(event_folder, "broadcast_video.mp4.txt")
        with open(mock_path, "w", encoding="utf-8") as f:
            json.dump(mock_info, f, indent=2)
            
        url_path = os.path.join(event_folder, "video_url.txt")
        with open(url_path, "w", encoding="utf-8") as url_f:
            url_f.write("https://example.com/mock-heygen-video.mp4")
            
        try:
            event_data_path = os.path.join(event_folder, "event_data.json")
            if os.path.exists(event_data_path):
                with open(event_data_path, "r", encoding="utf-8") as ed_f:
                    ed_data = json.load(ed_f)
                ed_data["video_url"] = "https://example.com/mock-heygen-video.mp4"
                with open(event_data_path, "w", encoding="utf-8") as ed_f:
                    json.dump(ed_data, ed_f, indent=2)
        except Exception as ed_ex:
            logger.warning(f"Failed to update event_data.json with video_url: {ed_ex}")
            
        logger.info(f"[generate_heygen_video] Saved mock video description to {mock_path}")
        return f"Dry-run video generation completed. Details written to {mock_path}"

    # LIVE MODE
    api_key = settings.HEYGEN_API_KEY
    if not api_key:
        return "Error: HEYGEN_API_KEY is not set in environment/settings. Cannot execute live video generation."

    # Upload the earthquake map as an asset if it exists
    map_path = os.path.join(event_folder, "earthquake_map.png")
    map_asset_id = None
    if os.path.exists(map_path):
        logger.info(f"Found earthquake map at {map_path}. Uploading to HeyGen...")
        map_asset_id = upload_heygen_asset(api_key, map_path)

    video_inputs = []
    for speaker, text in scenes:
        speaker_lower = speaker.lower()
        speaker_cfg = DEFAULT_SPEAKER
        for key in SPEAKER_MAP:
            if key in speaker_lower:
                speaker_cfg = SPEAKER_MAP[key]
                break

        # Character configuration matching colleague structure
        character_dict = {
            "type": "avatar",
            "avatar_id": speaker_cfg["avatar_id"],
            "avatar_style": "closeUp",
            "use_avatar_iv_model": False,
            "matting": True
        }
        
        # Add appropriate prompt based on speaker role
        if "anchor" in speaker_lower:
            character_dict["prompt"] = "calm and composed"
        else:
            character_dict["prompt"] = "professional and informative"

        # Voice configuration
        voice_dict = {
            "type": "text",
            "voice_id": speaker_cfg["voice_id"],
            "input_text": text,
            "speed": 1.0
        }

        # Background configuration (Bob's scene gets the dynamic map, Anchor gets color)
        if "bob" in speaker_lower or "seismologist" in speaker_lower or "hendricks" in speaker_lower:
            if map_asset_id:
                bg_dict = {
                    "type": "image",
                    "image_asset_id": map_asset_id,
                    "play_style": "fit_to_scene"
                }
            else:
                bg_dict = {
                    "type": "color",
                    "color": "#16213e"
                }
        else:
            bg_dict = {
                "type": "color",
                "color": "#1a1a2e"
            }

        video_inputs.append({
            "character": character_dict,
            "voice": voice_dict,
            "background": bg_dict
        })

    payload = {
        "video_inputs": video_inputs,
        "dimension": {
            "width": 1920,
            "height": 1080
        },
        "title": f"EMO AI Emergency Broadcast — {os.path.basename(event_folder)}"
    }

    gen_url = "https://api.heygen.com/v2/video/generate"
    headers = {
        "X-Api-Key": api_key,
        "Content-Type": "application/json"
    }

    logger.info(f"Submitting video job to HeyGen for {len(video_inputs)} scenes...")
    try:
        response = requests.post(gen_url, json=payload, headers=headers, timeout=15)
        if response.status_code == 400 and ("Avatar IV" in response.text or "avatar iv" in response.text.lower()):
            logger.info("HeyGen returned Avatar IV error. Retrying with use_avatar_iv_model=False...")
            for vi in video_inputs:
                if "character" in vi and vi["character"].get("use_avatar_iv_model") is True:
                    vi["character"]["use_avatar_iv_model"] = False
            response = requests.post(gen_url, json=payload, headers=headers, timeout=15)

        if response.status_code != 200:
            logger.error(f"HeyGen generate error {response.status_code}: {response.text}")
        response.raise_for_status()
        res_json = response.json()
        
        # Check v2 response structure
        # Normally returns: {"code": 100, "data": {"video_id": "..."}}
        data = res_json.get("data", {})
        video_id = data.get("video_id")
        if not video_id:
            return f"Error: HeyGen API did not return video_id. Response: {res_json}"

        logger.info(f"HeyGen video generation started. Video ID: {video_id}")
        
        # Poll for completion (max 10 minutes)
        status_url = f"https://api.heygen.com/v3/videos/{video_id}"
        status_headers = {
            "X-Api-Key": api_key
        }
        
        max_attempts = 60
        poll_interval = 10
        for attempt in range(max_attempts):
            logger.info(f"Polling HeyGen status (attempt {attempt+1}/{max_attempts})...")
            try:
                status_resp = requests.get(status_url, headers=status_headers, timeout=10)
                status_resp.raise_for_status()
                status_json = status_resp.json()
                
                # Check response format: {"code": 100, "data": {"status": "completed", "video_url": "..."}}
                # or similar v3 formats
                status_data = status_json.get("data", {})
                status_val = status_data.get("status")
                
                logger.info(f"Current Video Status: {status_val}")
                if status_val == "completed":
                    video_url = status_data.get("video_url") or status_data.get("download_url")
                    if not video_url:
                        return "Error: HeyGen video completed but no download URL found."
                    
                    # Download video
                    video_path = os.path.join(event_folder, "broadcast_video.mp4")
                    logger.info(f"Downloading finished video from {video_url}...")
                    video_file_resp = requests.get(video_url, stream=True, timeout=30)
                    video_file_resp.raise_for_status()
                    with open(video_path, "wb") as f:
                        for chunk in video_file_resp.iter_content(chunk_size=8192):
                            f.write(chunk)
                    
                    logger.info(f"Successfully downloaded broadcast video to {video_path}")
                    
                    # Write video_url.txt
                    url_path = os.path.join(event_folder, "video_url.txt")
                    try:
                        with open(url_path, "w", encoding="utf-8") as url_f:
                            url_f.write(video_url)
                    except Exception as e:
                        logger.warning(f"Failed to write video_url.txt: {e}")

                    # Update event_data.json with video url
                    try:
                        event_data_path = os.path.join(event_folder, "event_data.json")
                        if os.path.exists(event_data_path):
                            with open(event_data_path, "r", encoding="utf-8") as ed_f:
                                ed_data = json.load(ed_f)
                            ed_data["video_url"] = video_url
                            with open(event_data_path, "w", encoding="utf-8") as ed_f:
                                json.dump(ed_data, ed_f, indent=2)
                    except Exception as ed_ex:
                        logger.warning(f"Failed to update event_data.json with video_url: {ed_ex}")

                    return f"Live video generation completed and downloaded to {video_path}"
                
                elif status_val == "failed":
                    error_msg = status_data.get("error") or "Unknown error"
                    return f"Error: HeyGen video generation failed: {error_msg}"
                
            except Exception as poll_ex:
                logger.warning(f"Error polling HeyGen status: {poll_ex}")
            
            time.sleep(poll_interval)
            
        return f"Timeout: HeyGen video generation did not complete within 10 minutes. Video ID is: {video_id}"

    except Exception as e:
        logger.error(f"Error communicating with HeyGen API: {e}")
        return f"Error generating HeyGen video: {e}"
