import json
import os
import urllib.request
import urllib.error
from pathlib import Path

from dotenv import load_dotenv

CAMPAIGN_ID = 157584
BASE_URL = "https://trackmania.io/api"
FOLDER = Path(__file__).resolve().parent
DATA_FILE = FOLDER / "pb_data.json"

load_dotenv(FOLDER / ".env")
WEBHOOK_URL = os.getenv("LEADERBOARD_DISCORD_WEBHOOK_URL")


def get_json(url):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "SpamShock-TrackmaniaLeaderboard/1.0",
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


def format_time(milliseconds):
    if milliseconds is None:
        return "—"
    minutes = milliseconds // 60000
    seconds = (milliseconds % 60000) / 1000
    if minutes:
        return f"{minutes}:{seconds:06.3f}"
    return f"{seconds:.3f}s"


def format_rank(record):
    if not record or record.get("position") is None:
        return "rank unknown"
    return f"#{record['position']:,}"


def build_description(maps, records, campaign_name):
    # The campaign API's playlist entries do not reliably include a position
    # field. The sorted playlist order is the track order, starting at 01.
    rows = []
    for track_number, track in enumerate(maps, start=1):
        map_uid = track.get("mapUid")
        if not map_uid:
            continue

        saved_track = records.get(map_uid, {})
        spamshock = saved_track.get("SpamShock")
        crisfer = saved_track.get("crisfer_96")
        spam_time = spamshock.get("time_ms") if spamshock else None
        crisfer_time = crisfer.get("time_ms") if crisfer else None

        spam_cell = format_time(spam_time)
        crisfer_cell = format_time(crisfer_time)
        spam_rank = format_rank(spamshock)
        crisfer_rank = format_rank(crisfer)

        if spam_time is not None:
            spam_cell += f" ({spam_rank})"
        if crisfer_time is not None:
            crisfer_cell += f" ({crisfer_rank})"

        if spam_time is not None and crisfer_time is not None:
            if spam_time < crisfer_time:
                spam_cell = f"* {spam_cell}"
                crisfer_cell += f" (+{format_time(crisfer_time - spam_time)})"
            elif crisfer_time < spam_time:
                crisfer_cell = f"* {crisfer_cell}"
                spam_cell += f" (+{format_time(spam_time - crisfer_time)})"
            else:
                spam_cell = f"= {spam_cell}"
                crisfer_cell = f"= {crisfer_cell}"

        season_name = campaign_name.split()[0]
        track_name = f"{season_name} {track_number:02d}"
        rows.append((track_name, spam_cell, crisfer_cell))

    track_width = max(len("Track"), *(len(row[0]) for row in rows))
    spam_width = max(len("SpamShock"), *(len(row[1]) for row in rows))

    lines = [
        f"{'Track'.ljust(track_width)}  {'SpamShock'.ljust(spam_width)}  crisfer_96",
        f"{'-' * track_width}  {'-' * spam_width}  {'-' * len('crisfer_96')}",
    ]
    for track_name, spam_cell, crisfer_cell in rows:
        lines.append(
            f"{track_name.ljust(track_width)}  "
            f"{spam_cell.ljust(spam_width)}  {crisfer_cell}"
        )

    lines.extend([
        "",
        "* = faster PB    = = tied PB",
    ])
    description = "```text\n" + "\n".join(lines) + "\n```"
    if len(description) > 4096:
        raise RuntimeError(
            "The leaderboard is too long for one Discord embed "
            f"({len(description)} characters)."
        )
    return description


def discord_request(url, method, payload=None):
    body = None
    headers = {"User-Agent": "TrackmaniaLeaderboard/1.0"}
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        url, data=body, headers=headers, method=method
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        response_body = response.read().decode("utf-8")
        return json.loads(response_body) if response_body else {}


def publish_leaderboard(data, embed):
    message_id = data.get("_leaderboard_message_id")
    payload = {"embeds": [embed]}
    if message_id:
        edit_url = f"{WEBHOOK_URL}/messages/{message_id}"
        try:
            discord_request(edit_url, "PATCH", payload)
            print(f"Updated existing leaderboard message ({message_id}).")
            return
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            print("Saved message not found; creating a replacement.")
    create_url = WEBHOOK_URL + ("&" if "?" in WEBHOOK_URL else "?") + "wait=true"
    result = discord_request(create_url, "POST", payload)
    new_message_id = result.get("id")
    if not new_message_id:
        raise RuntimeError("Discord did not return a message ID.")

    data["_leaderboard_message_id"] = new_message_id
    save_data(data)
    print(f"Created leaderboard message ({new_message_id}).")


def main():
    if not WEBHOOK_URL:
        raise RuntimeError(
            "LEADERBOARD_DISCORD_WEBHOOK_URL is missing. "
            "Check the GitHub Actions secret or local .env file."
        )

    data = load_data()
    campaign = get_json(f"{BASE_URL}/campaign/seasonal/{CAMPAIGN_ID}")
    maps = campaign.get("playlist") or []
    if not maps:
        raise RuntimeError("No campaign tracks were returned by Trackmania.io.")
    maps.sort(key=lambda item: item.get("position", 0))
    campaign_name = campaign.get("name", "Seasonal Campaign")

    description = build_description(
        maps, data.get("records", {}), campaign_name
    )

    embed = {
        "title": f"{campaign_name} — Head-to-Head PB Leaderboard",
        "description": description,
        "footer": {
            "text": (
                "Personal bests and worldwide ranks from "
                "the Trackmania PB tracker"
            )
        },
    }
    publish_leaderboard(data, embed)
    print("Leaderboard update complete.")


if __name__ == "__main__":
    main()
