import json
import os
import urllib.request
import urllib.error
from pathlib import Path
from dotenv import load_dotenv

# ==========================================
# CONFIGURATION
# ==========================================

CAMPAIGN_ID = 157584  # Fall 2026
BASE_URL = "https://trackmania.io/api"

FOLDER = Path(__file__).resolve().parent
DATA_FILE = FOLDER / "pb_data.json"

load_dotenv(FOLDER / ".env")
WEBHOOK_URL = os.getenv("WORLD_RANKINGS_DISCORD_WEBHOOK_URL")

PLAYERS = ("SpamShock", "crisfer_96")
TOP_COUNT = 25


# ==========================================
# HTTP AND SAVED DATA
# ==========================================

def get_json(url):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "SpamShock-TrackmaniaWorldRankings/1.0",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def load_data():
    if not DATA_FILE.exists():
        raise RuntimeError("pb_data.json was not found.")

    with open(DATA_FILE, "r", encoding="utf-8") as file:
        return json.load(file)


def save_data(data):
    temporary_file = DATA_FILE.with_suffix(".tmp")
    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=4)
    temporary_file.replace(DATA_FILE)


# ==========================================
# FORMATTING
# ==========================================

def format_time(milliseconds):
    minutes = milliseconds // 60000
    seconds = (milliseconds % 60000) / 1000
    return f"{minutes}:{seconds:06.3f}" if minutes else f"{seconds:.3f}"


def medal_for(position):
    return {
        1: "🥇",
        2: "🥈",
        3: "🥉",
    }.get(position, "  ")


# ==========================================
# BUILD TOP 25
# ==========================================

def collect_ranked_records(campaign, records):
    campaign_name = campaign.get("name", "Seasonal Campaign")
    season = campaign_name.split()[0]

    track_names = {}
    for item in campaign.get("playlist") or []:
        map_uid = item.get("mapUid")
        if not map_uid:
            continue

        track_number = item.get("position")
        if not isinstance(track_number, int):
            continue

        track_names[map_uid] = f"{season} {track_number:02d}"

    ranked = []

    for map_uid, track_records in records.items():
        track_name = track_names.get(map_uid)
        if not track_name:
            continue

        for player_name in PLAYERS:
            record = track_records.get(player_name) or {}
            world_rank = record.get("position")
            time_ms = record.get("time_ms")

            if not isinstance(world_rank, int) or not isinstance(time_ms, (int, float)):
                continue

            ranked.append({
                "player": player_name,
                "time_ms": time_ms,
                "world_rank": world_rank,
                "track": track_name,
            })

    # Best worldwide rank first. Time and player name make ties deterministic.
    ranked.sort(
        key=lambda item: (
            item["world_rank"],
            item["time_ms"],
            item["player"].casefold(),
        )
    )

    return ranked[:TOP_COUNT]


def build_description(ranked):
    lines = [
        "🏆 FALL 2026 — BEST WORLD RANKINGS",
        "SpamShock + crisfer_96 | Top 25 PBs by worldwide rank",
        "",
    ]

    if not ranked:
        lines.append("No ranked personal bests have been saved yet.")
    else:
        for index, item in enumerate(ranked, start=1):
            medal = medal_for(index)
            lines.append(
                f"{medal} #{index:02d}  "
                f"{item['player']:<11} "
                f"{format_time(item['time_ms'])}  "
                f"(World #{item['world_rank']:,})  "
                f"— {item['track']}"
            )

    lines.extend([
        "",
        "Each entry is one player's PB on one track.",
        "Sorted by worldwide rank (lower number = better).",
    ])

    description = "```text\n" + "\n".join(lines) + "\n```"
    if len(description) > 4096:
        raise RuntimeError(
            f"World rankings description is too long ({len(description)} characters)."
        )

    return description


# ==========================================
# DISCORD MESSAGE
# ==========================================

def discord_request(url, method, payload=None):
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"User-Agent": "TrackmaniaWorldRankings/1.0"}

    if body is not None:
        headers["Content-Type"] = "application/json"

    request = urllib.request.Request(
        url,
        data=body,
        headers=headers,
        method=method,
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        result = response.read().decode("utf-8")
        return json.loads(result) if result else {}


def publish_leaderboard(data, embed):
    payload = {"embeds": [embed]}
    message_id = data.get("_world_rankings_message_id")

    if message_id:
        try:
            discord_request(
                f"{WEBHOOK_URL}/messages/{message_id}",
                "PATCH",
                payload,
            )
            print(f"Updated existing world rankings message ({message_id}).")
            return
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            print("Saved world rankings message not found; creating a replacement.")

    separator = "&" if "?" in WEBHOOK_URL else "?"
    result = discord_request(
        WEBHOOK_URL + separator + "wait=true",
        "POST",
        payload,
    )

    new_id = result.get("id")
    if not new_id:
        raise RuntimeError("Discord did not return a message ID.")

    data["_world_rankings_message_id"] = new_id
    save_data(data)
    print(f"Created world rankings message ({new_id}).")


# ==========================================
# MAIN
# ==========================================

def main():
    if not WEBHOOK_URL:
        raise RuntimeError(
            "WORLD_RANKINGS_DISCORD_WEBHOOK_URL is missing. "
            "Add it as a GitHub Actions secret or to your local .env file."
        )

    data = load_data()
    campaign = get_json(f"{BASE_URL}/campaign/seasonal/{CAMPAIGN_ID}")

    ranked = collect_ranked_records(
        campaign,
        data.get("records", {}),
    )

    description = build_description(ranked)
    campaign_name = campaign.get("name", "Fall 2026")

    embed = {
        "title": f"{campaign_name} — Best World Rankings (Top 25)",
        "description": description,
        "footer": {
            "text": "SpamShock and crisfer_96 • Saved PBs and worldwide ranks",
        },
    }

    publish_leaderboard(data, embed)
    print(f"World rankings update complete: {len(ranked)} entries displayed.")


if __name__ == "__main__":
    main()
