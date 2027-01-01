
import json
import os
import urllib.request
import urllib.error
from pathlib import Path
from dotenv import load_dotenv

CAMPAIGN_ID = 168508
BASE_URL = "https://trackmania.io/api"
FOLDER = Path(__file__).resolve().parent
DATA_FILE = FOLDER / "winter_2027_data.json"

load_dotenv(FOLDER / ".env")
WEBHOOK_URL = os.getenv("LEADERBOARD_DISCORD_WEBHOOK_URL")


def get_json(url):
    request = urllib.request.Request(url, headers={
        "User-Agent": "SpamShock-TrackmaniaLeaderboard/1.0",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def load_data():
    if not DATA_FILE.exists():
        raise RuntimeError("winter_2027_data.json was not found.")
    with open(DATA_FILE, "r", encoding="utf-8") as file:
        return json.load(file)


def save_data(data):
    temporary_file = DATA_FILE.with_suffix(".tmp")
    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=4)
    temporary_file.replace(DATA_FILE)


def format_time(ms):
    if ms is None:
        return "—"
    minutes = ms // 60000
    seconds = (ms % 60000) / 1000
    return f"{minutes}:{seconds:06.3f}" if minutes else f"{seconds:.3f}"


def format_rank(record):
    if not record or record.get("position") is None:
        return "rank unknown"
    return f"#{record['position']:,}"


def build_description(maps, records, campaign_name):
    season = campaign_name.split()[0]
    width = len("crisfer_96")
    lines = [f"🏁 {campaign_name.upper()} — HEAD-TO-HEAD", ""]

    for number, track in enumerate(maps, start=1):
        map_uid = track.get("mapUid")
        if not map_uid:
            continue

        saved = records.get(map_uid, {})
        players = []
        missing = []

        for name in ("SpamShock", "crisfer_96"):
            record = saved.get(name)
            ms = record.get("time_ms") if record else None

            if ms is None:
                missing.append(name)
            else:
                players.append((name, ms, record))

        players.sort(key=lambda item: item[1])
        lines.append(f"━━ {season} {number:02d} ━━")

        if len(players) == 2:
            first, second = players
            gap = second[1] - first[1]

            if gap == 0:
                lines.append(
                    f"🤝 {first[0].ljust(width)}  {format_time(first[1])} "
                    f"({format_rank(first[2])})"
                )
                lines.append(
                    f"🤝 {second[0].ljust(width)}  {format_time(second[1])} "
                    f"({format_rank(second[2])})  (TIED)"
                )
            else:
                lines.append(
                    f"🏆 {first[0].ljust(width)}  {format_time(first[1])} "
                    f"({format_rank(first[2])})"
                )
                lines.append(
                    f"   {second[0].ljust(width)}  {format_time(second[1])} "
                    f"({format_rank(second[2])})  (+{format_time(gap)})"
                )

        elif len(players) == 1:
            name, ms, record = players[0]
            lines.append(
                f"•  {name.ljust(width)}  {format_time(ms)} "
                f"({format_rank(record)})"
            )

        for name in missing:
            lines.append(f"   {name.ljust(width)}  —")

        if not players:
            lines.append("   No personal bests recorded")

        lines.append("")

    lines.append("🏆 Faster PB    (+time) = gap to the faster PB")

    description = "```text\n" + "\n".join(lines) + "\n```"

    if len(description) > 4096:
        raise RuntimeError(
            f"Leaderboard too long for one Discord embed ({len(description)} chars)."
        )

    return description


def discord_request(url, method, payload=None):
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"User-Agent": "TrackmaniaLeaderboard/1.0"}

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
    message_id = data.get("_leaderboard_message_id")

    if message_id:
        try:
            discord_request(
                f"{WEBHOOK_URL}/messages/{message_id}",
                "PATCH",
                payload,
            )
            print(f"Updated existing Winter leaderboard message ({message_id}).")
            return

        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise

            print("Saved Winter message not found; creating a replacement.")

    separator = "&" if "?" in WEBHOOK_URL else "?"

    result = discord_request(
        WEBHOOK_URL + separator + "wait=true",
        "POST",
        payload,
    )

    new_id = result.get("id")

    if not new_id:
        raise RuntimeError("Discord did not return a message ID.")

    data["_leaderboard_message_id"] = new_id
    save_data(data)

    print(f"Created Winter leaderboard message ({new_id}).")


def main():
    if not WEBHOOK_URL:
        raise RuntimeError(
            "LEADERBOARD_DISCORD_WEBHOOK_URL is missing. "
            "Check the GitHub Actions secret or local .env file."
        )

    data = load_data()

    campaign = get_json(
        f"{BASE_URL}/campaign/seasonal/{CAMPAIGN_ID}"
    )

    maps = campaign.get("playlist") or []

    if not maps:
        raise RuntimeError(
            "No Winter campaign tracks were returned by Trackmania.io."
        )

    maps.sort(key=lambda item: item.get("position", 0))

    campaign_name = campaign.get("name", "Winter 2027")

    description = build_description(
        maps,
        data.get("records", {}),
        campaign_name,
    )

    embed = {
        "title": f"{campaign_name} — Head-to-Head PB Leaderboard",
        "description": description,
        "footer": {
            "text": "Personal bests and worldwide ranks from the Trackmania PB tracker",
        },
    }

    publish_leaderboard(data, embed)

    print("Winter leaderboard update complete.")


if __name__ == "__main__":
    main()
