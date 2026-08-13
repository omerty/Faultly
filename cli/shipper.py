import httpx
import json
import os

DEFAULT_API_URL = "http://localhost:8000"


def ship_to_agentrca(
    scan_result: dict,
    source_id: str,
    api_url: str = DEFAULT_API_URL,
    api_key: str = None
) -> dict:
    """
    Ship scanned files and metadata to Faultly /index endpoint.
    Returns the server response.
    """

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key

    # Build the payload
    payload = {
        "source_id": source_id,
        "directory": scan_result["directory"],
        "files": [
            {
                "path": f["path"],
                "source": f["source"],
                "size": f["size"],
                "functions": [
                    {
                        "name": fn["name"],
                        "line_start": fn["line_start"],
                        "line_end": fn["line_end"],
                        "source": fn["source"],
                        "patterns": fn["patterns"],
                        "inferred_role": fn["inferred_role"],
                        "calls": fn["calls"]
                    }
                    for fn in f["functions"]
                ],
                "handoff_points": f["handoff_points"],
                "state_mutations": f["state_mutations"]
            }
            for f in scan_result["files"]
        ],
        "summary": {
            "total_files": len(scan_result["files"]),
            "total_functions": scan_result["total_functions"],
            "handoff_points": len(scan_result["handoff_points"]),
            "state_mutations": len(scan_result["state_mutations"])
        }
    }

    try:
        response = httpx.post(
            f"{api_url}/index",
            json=payload,
            headers=headers,
            timeout=60.0
        )
        response.raise_for_status()
        return response.json()

    except httpx.ConnectError:
        return {
            "error": f"Cannot connect to Faultly at {api_url}. "
                     f"Make sure uvicorn is running on port 8000."
        }
    except httpx.HTTPStatusError as e:
        return {
            "error": f"Server returned {e.response.status_code}: "
                     f"{e.response.text[:200]}"
        }
    except Exception as e:
        return {"error": str(e)}
