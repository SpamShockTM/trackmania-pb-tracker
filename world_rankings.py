
import json
import os
import urllib.request
import urllib.error
from pathlib import Path
from dotenv import load_dotenv

WINTER_CAMPAIGN_ID = 168508
BASE_URL = "https://trackmania.io/api"
FOLDER = Path(__file__).resolve().parent

FALL_DATA_FILE = FOLDER / "fall_2026_data.json"
WINTER_DATA_FILE = FOLDER / "winter_2027_data.json"

load_dotenv(FOLDER / ".env")
WEBHOOK_URL = os.getenv("WORLD_RANKINGS_DISCORD_WEBHOOK_URL")

PLAYERS = ("SpamShock", "crisfer_96")
TOP_COUNT = 25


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


def load_data(file_path):
    if not file_path.exists():
        raise RuntimeError(f"{file_path.name} was not found.")

    with open(file_path, "r", encoding="utf-8") as file:
        return json.load(file)


def save_winter_data(data):
    temporary_file = WINTER_DATA_FILE.with_suffix(".tmp")

    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=4)

    temporary_file.replace(WINTER_DATA_FILE)


def format_time(milliseconds):
    minutes = milliseconds // 60000
    seconds = (milliseconds % 60000) / 1000
    return f"{minutes}:{seconds:06.3f}" if minutes else f"{seconds:.3f}"


def medal_for(position):
    return {1: "🥇", 2: "🥈", 3: "🥉"}.get(position, "  ")


def collect_fall_records(records):
    ranked = []

    # The archived Fall records retain their original track order.
    for number, (map_uid, saved) in enumerate(records.items(), start=1):
        track_name = f"Fall {number:02d}"

        for player_name in PLAYERS:
            record = saved.get(player_name)

            if not record:
                continue

            world_rank = record.get("position")
            time_ms = record.get("time_ms")

            if world_rank is None or time_ms is None:
                continue

            ranked.append({
                "player": player_name,
                "time_ms": int(time_ms),
                "world_rank": int(world_rank),
                "track": track_name,
            })

    return ranked


def collect_winter_records(maps, records):
    ranked = []

    maps.sort(key=lambda item: int(item.get("position", 0)))

    for number, track in enumerate(maps, start=1):
        map_uid = track.get("mapUid")

        if not map_uid:
            continue

        saved = records.get(map_uid, {})
        track_name = f"Winter {number:02d}"

        for player_name in PLAYERS:
            record = saved.get(player_name)

            if not record:
                continue

            world_rank = record.get("position")
            time_ms = record.get("time_ms")

            if world_rank is None or time_ms is None:
                continue

            ranked.append({
                "player": player_name,
                "time_ms": int(time_ms),
                "world_rank": int(world_rank),
                "track": track_name,
            })

    return ranked


def build_description(ranked):
    lines = [
        "🏆 FALL 2026 + WINTER 2027 — BEST WORLD RANKINGS",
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


def publish_leaderboard(data, embed, message_id):
    payload = {"embeds": [embed]}

    if message_id:
        try:
            discord_request(
                f"{WEBHOOK_URL}/messages/{message_id}",
                "PATCH",
                payload,
            )

            data["_world_rankings_message_id"] = message_id
            save_winter_data(data)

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
    save_winter_data(data)

    print(f"Created world rankings message ({new_id}).")


def main():
    if not WEBHOOK_URL:
        raise RuntimeError(
            "WORLD_RANKINGS_DISCORD_WEBHOOK_URL is missing. "
            "Check the GitHub Actions secret or local .env file."
        )

    # Read the archived Fall data without ever modifying it.
    fall_data = load_data(FALL_DATA_FILE)

    # Winter data is the only data file this script will save.
    winter_data = load_data(WINTER_DATA_FILE)

    # Fetch only the Winter campaign.
    campaign = get_json(
        f"{BASE_URL}/campaign/seasonal/{WINTER_CAMPAIGN_ID}"
    )

    maps = campaign.get("playlist") or []

    if not maps:
        raise RuntimeError(
            "No Winter campaign tracks were returned by Trackmania.io."
        )

    fall_records = collect_fall_records(
        fall_data.get("records", {})
    )

    winter_records = collect_winter_records(
        maps,
        winter_data.get("records", {}),
    )

    ranked = fall_records + winter_records

    ranked.sort(
        key=lambda item: (
            item["world_rank"],
            item["time_ms"],
            item["player"].casefold(),
        )
    )

    ranked = ranked[:TOP_COUNT]

    print(f"Fall ranked records found: {len(fall_records)}")
    print(f"Winter ranked records found: {len(winter_records)}")
    print(f"Combined ranked records found: {len(fall_records) + len(winter_records)}")

    description = build_description(ranked)

    embed = {
        "title": "Fall 2026 + Winter 2027 — Best World Rankings (Top 25)",
        "description": description,
        "footer": {
            "text": "SpamShock and crisfer_96 • Saved PBs and worldwide ranks",
        },
    }

    # Reuse the existing message ID from the Fall archive.
    # The archive itself is never saved or changed.
    message_id = (
        fall_data.get("_world_rankings_message_id")
        or winter_data.get("_world_rankings_message_id")
    )

    publish_leaderboard(winter_data, embed, message_id)

    print(
        f"World rankings update complete: {len(ranked)} entries displayed."
    )


if __name__ == "__main__":
    main()
