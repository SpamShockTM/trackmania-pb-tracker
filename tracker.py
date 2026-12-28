import json
import os
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path
from dotenv import load_dotenv


# ==========================================
# CONFIGURATION
# ==========================================

CAMPAIGN_ID = 157584

CHECK_INTERVAL = 30 * 60

PAGE_SIZE = 100
MAX_POSITIONS = 10000

REQUEST_DELAY = 3
RATE_LIMIT_FALLBACK = 90

BASE_URL = "https://trackmania.io/api"

PLAYERS = {
    "SpamShock": "3de4a70d-284e-40bc-b878-ecf729f9e4ff",
    "crisfer_96": "c4e32501-e4de-4111-8dee-389290d6ebf6",
}

FOLDER = Path(__file__).resolve().parent
DATA_FILE = FOLDER / "pb_data.json"

load_dotenv(FOLDER / ".env")
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")


# ==========================================
# HTTP REQUESTS
# ==========================================

def get_json(url):
    headers = {
        "User-Agent": "SpamShock-TrackmaniaPBTracker/1.0",
        "Accept": "application/json",
    }

    for attempt in range(4):
        request = urllib.request.Request(url, headers=headers)

        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))

        except urllib.error.HTTPError as error:
            if error.code == 429:
                retry_after = error.headers.get("Retry-After")

                try:
                    wait = float(retry_after)
                except (TypeError, ValueError):
                    wait = RATE_LIMIT_FALLBACK

                print(f"Rate limited. Waiting {wait} seconds...")
                time.sleep(wait)
                continue

            if error.code >= 500 and attempt < 3:
                wait = 15 * (attempt + 1)
                print(f"Server error. Retrying in {wait} seconds...")
                time.sleep(wait)
                continue

            raise

        except Exception:
            if attempt == 3:
                raise

            wait = 10 * (attempt + 1)
            print(f"Connection problem. Retrying in {wait} seconds...")
            time.sleep(wait)

    raise RuntimeError("Could not retrieve API data after retries.")


# ==========================================
# DISCORD
# ==========================================

def send_discord(message):
    if not DISCORD_WEBHOOK_URL:
        print("Discord webhook missing from .env!")
        return False

    payload = {"content": message}

    request = urllib.request.Request(
        DISCORD_WEBHOOK_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "User-Agent": "TrackmaniaPBBot/1.0",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status in (200, 204)

    except Exception as error:
        print(f"Discord notification failed: {error}")
        return False


# ==========================================
# SAVED RECORDS
# ==========================================

def load_data():
    if not DATA_FILE.exists():
        return None

    try:
        with open(DATA_FILE, "r", encoding="utf-8") as file:
            return json.load(file)

    except (OSError, json.JSONDecodeError) as error:
        print(f"Could not read saved data: {error}")
        return None


def save_data(data):
    temporary_file = DATA_FILE.with_suffix(".tmp")

    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=4)

    temporary_file.replace(DATA_FILE)


# ==========================================
# CAMPAIGN
# ==========================================

def get_campaign():
    url = f"{BASE_URL}/campaign/seasonal/{CAMPAIGN_ID}"

    campaign = get_json(url)
    leaderboard_uid = campaign.get("leaderboarduid")

    if not leaderboard_uid:
        raise RuntimeError("Campaign leaderboard ID not found.")

    maps = []

    for item in campaign.get("playlist", []):
        map_uid = item.get("mapUid")

        if not map_uid:
            continue

        position = item.get("position", len(maps) + 1)

        maps.append({
            "uid": map_uid,
            "name": f"{campaign['name']} - {position:02d}",
            "position": position,
        })

    maps.sort(key=lambda item: item["position"])

    if not maps:
        raise RuntimeError("No campaign maps found.")

    return campaign, leaderboard_uid, maps


# ==========================================
# LEADERBOARD PAGE ACCESS
# ==========================================

def get_leaderboard_page(leaderboard_uid, map_uid, offset, page_cache):
    """
    Retrieve one 100-entry page. Pages are cached so that searches for
    both players can reuse a page already downloaded during this map check.
    """
    if offset in page_cache:
        return page_cache[offset]

    url = (
        f"{BASE_URL}/leaderboard/"
        f"{leaderboard_uid}/{map_uid}"
        f"?offset={offset}&length={PAGE_SIZE}"
    )

    data = get_json(url)
    records = data.get("tops") or []
    page_cache[offset] = records

    # Keep requests comfortably spaced to reduce rate-limit responses.
    time.sleep(REQUEST_DELAY)

    return records


def find_player_in_page(records, player_id):
    for record in records:
        player = record.get("player") or {}

        if player.get("id") == player_id:
            return {
                "time_ms": record.get("time"),
                "position": record.get("position"),
            }

    return None


def page_times(records):
    times = []

    for record in records:
        value = record.get("time")

        if isinstance(value, (int, float)):
            times.append(value)

    return times


# ==========================================
# SMART SEARCH FOR AN EXISTING PB
# ==========================================

def find_existing_player(
    leaderboard_uid,
    map_uid,
    player_name,
    player_id,
    old_record,
    page_cache,
):
    """
    Search around the saved rank first.

    If the player is not there:
    - If the page contains only times faster than or equal to the old PB,
      continue towards worse ranks.
    - Once a strictly slower time is encountered, reverse direction and
      search towards better ranks.
    - If the initial page already contains slower times, search better ranks.

    The account ID, not the display name, is used to identify the player.
    """

    old_position = old_record.get("position")
    old_time = old_record.get("time_ms")

    if not isinstance(old_position, int) or not isinstance(old_time, (int, float)):
        print(f"  {player_name}: Saved position/time is invalid; using full scan.")
        return find_new_player_from_top(
            leaderboard_uid, map_uid, player_name, player_id, page_cache
        )

    # Centre a 100-entry page around the previous position.
    initial_offset = max(0, old_position - (PAGE_SIZE // 2 + 1))

    print(
        f"  {player_name}: searching around previous position "
        f"{old_position}..."
    )

    initial_page = get_leaderboard_page(
        leaderboard_uid, map_uid, initial_offset, page_cache
    )

    match = find_player_in_page(initial_page, player_id)
    if match:
        return match

    initial_times = page_times(initial_page)

    if not initial_page:
        print(
            f"  {player_name}: the old rank is now beyond the returned "
            "leaderboard; searching towards better ranks."
        )

        offset = initial_offset - PAGE_SIZE
        while offset >= 0:
            records = get_leaderboard_page(
                leaderboard_uid, map_uid, offset, page_cache
            )

            match = find_player_in_page(records, player_id)
            if match:
                return match

            if offset == 0 or len(records) < PAGE_SIZE:
                break

            offset -= PAGE_SIZE

        print(f"  {player_name}: not found in better ranks.")
        return None

    if not initial_times:
        print(f"  {player_name}: leaderboard page had no usable times.")
        return None

    # If the end of this page is slower than the old PB, the player's
    # current record (if still present) must be towards better ranks.
    if max(initial_times) > old_time:
        direction = "better"
        print(
            f"  {player_name}: slower times found near the old rank; "
            "searching towards better ranks."
        )
    else:
        direction = "worse"
        print(
            f"  {player_name}: nearby times are still as fast as or faster "
            "than the old PB; searching towards worse ranks."
        )

    if direction == "worse":
        offset = initial_offset + PAGE_SIZE

        while offset < MAX_POSITIONS:
            records = get_leaderboard_page(
                leaderboard_uid, map_uid, offset, page_cache
            )

            if not records:
                print(f"  {player_name}: reached the end of the leaderboard.")
                return None

            match = find_player_in_page(records, player_id)
            if match:
                return match

            times = page_times(records)

            if times and max(times) > old_time:
                print(
                    f"  {player_name}: encountered a time slower than "
                    f"{old_time / 1000:.3f}s; reversing towards better ranks."
                )
                direction = "better"
                break

            if len(records) < PAGE_SIZE:
                print(f"  {player_name}: reached the end of the leaderboard.")
                return None

            offset += PAGE_SIZE

    # Search pages towards better ranks. This also handles the case where
    # the initial page already contained times slower than the old PB.
    offset = initial_offset - PAGE_SIZE

    while offset >= 0:
        records = get_leaderboard_page(
            leaderboard_uid, map_uid, offset, page_cache
        )

        match = find_player_in_page(records, player_id)
        if match:
            return match

        if offset == 0 or len(records) < PAGE_SIZE:
            break

        offset -= PAGE_SIZE

    print(
        f"  {player_name}: not found after searching both sides "
        "of the previous rank."
    )
    return None


# ==========================================
# INITIAL BASELINE FOR A MAP / PLAYER
# ==========================================

def find_new_player_from_top(
    leaderboard_uid,
    map_uid,
    player_name,
    player_id,
    page_cache,
):
    """
    A map/player without a saved PB has no useful starting rank.
    For its first baseline only, scan from the top, up to MAX_POSITIONS.
    """
    print(
        f"  {player_name}: no saved PB yet; scanning from the top "
        "to establish a baseline."
    )

    for offset in range(0, MAX_POSITIONS, PAGE_SIZE):
        records = get_leaderboard_page(
            leaderboard_uid, map_uid, offset, page_cache
        )

        if not records:
            break

        match = find_player_in_page(records, player_id)
        if match:
            return match

        if len(records) < PAGE_SIZE:
            break

    print(
        f"  {player_name}: not found within the first "
        f"{MAX_POSITIONS} leaderboard positions."
    )
    return None


def find_player_records(
    leaderboard_uid,
    map_uid,
    saved_track,
):
    found = {}
    page_cache = {}

    not_found_until = saved_track.setdefault("_not_found_until", {})

    for player_name, player_id in PLAYERS.items():
        old_record = saved_track.get(player_name)

        # A player outside the first 10,000 ranks (or without a record)
        # is retried once every 24 hours rather than on every 30-minute run.
        retry_after = not_found_until.get(player_name, 0)
        if not old_record and retry_after > time.time():
            remaining_hours = (retry_after - time.time()) / 3600
            print(
                f"  {player_name}: not found previously; "
                f"next full search in about {remaining_hours:.1f} hours."
            )
            continue

        if old_record:
            current = find_existing_player(
                leaderboard_uid,
                map_uid,
                player_name,
                player_id,
                old_record,
                page_cache,
            )
        else:
            current = find_new_player_from_top(
                leaderboard_uid,
                map_uid,
                player_name,
                player_id,
                page_cache,
            )

        if current:
            found[player_name] = current
            not_found_until.pop(player_name, None)
        elif not old_record:
            not_found_until[player_name] = time.time() + 24 * 60 * 60

    return found


# ==========================================
# TIME DISPLAY AND RIVALRY
# ==========================================

def format_time(milliseconds):
    if milliseconds is None:
        return "Unknown"

    minutes = milliseconds // 60000
    seconds = (milliseconds % 60000) / 1000

    if minutes:
        return f"{minutes}:{seconds:06.3f}"

    return f"{seconds:.3f}s"


def format_pb_time(milliseconds):
    """Format a Trackmania PB without adding a trailing seconds suffix."""
    minutes = milliseconds // 60000
    seconds = (milliseconds % 60000) / 1000

    if minutes:
        return f"{minutes}:{seconds:06.3f}"

    return f"{seconds:.3f}"


def format_seconds(milliseconds):
    """Format a time difference in seconds to three decimal places."""
    return f"{milliseconds / 1000:.3f}s"


def build_pb_notification(
    player_name,
    track_name,
    new_time,
    old_time,
    old_records,
    current_records,
):
    """
    Build a single-sentence PB notification describing the player's
    current position in the head-to-head rivalry.
    """

    opponent_name = next(
        name for name in PLAYERS if name != player_name
    )

    opponent_record = (
        current_records.get(opponent_name)
        or old_records.get(opponent_name)
    )

    improvement = old_time - new_time
    new_time_text = format_pb_time(new_time)
    improvement_text = format_seconds(improvement)

    if not opponent_record or opponent_record.get("time_ms") is None:
        return (
            f"{player_name} has set a new personal best on {track_name} "
            f"of {new_time_text}, beating his old time by "
            f"{improvement_text}."
        )

    opponent_time = opponent_record["time_ms"]
    opponent_time_text = format_pb_time(opponent_time)
    gap = abs(new_time - opponent_time)
    gap_text = format_seconds(gap)

    old_opponent_record = old_records.get(opponent_name)
    old_opponent_time = (
        old_opponent_record.get("time_ms")
        if old_opponent_record
        else None
    )

    # If there is no previous opponent PB to compare against, describe
    # the current head-to-head position without guessing how it changed.
    if not isinstance(old_opponent_time, (int, float)):
        if new_time < opponent_time:
            return (
                f"{player_name} has taken the lead over {opponent_name} "
                f"on {track_name}, setting a new personal best of "
                f"{new_time_text}, beating his old time by "
                f"{improvement_text} and leading {opponent_name}'s time "
                f"of {opponent_time_text} by {gap_text}."
            )

        if new_time > opponent_time:
            return (
                f"{player_name} is trailing {opponent_name} on {track_name}, "
                f"setting a new personal best of {new_time_text}, "
                f"beating his old time by {improvement_text}, and now "
                f"trailing {opponent_name}'s time of {opponent_time_text} "
                f"by {gap_text}."
            )

        return (
            f"{player_name} has drawn level with {opponent_name} on "
            f"{track_name}, setting a new personal best of {new_time_text} "
            f"and beating his old time by {improvement_text}."
        )

    old_player_record = old_records.get(player_name)
    old_player_time = (
        old_player_record.get("time_ms")
        if old_player_record
        else None
    )

    if not isinstance(old_player_time, (int, float)):
        old_player_time = old_time

    old_gap = abs(old_player_time - old_opponent_time)
    player_now_leads = new_time < opponent_time
    player_previously_led = old_player_time < old_opponent_time

    if new_time == opponent_time:
        return (
            f"{player_name} has drawn level with {opponent_name} on "
            f"{track_name}, setting a new personal best of {new_time_text}, "
            f"beating his old time by {improvement_text}."
        )

    if player_now_leads:
        if not player_previously_led:
            opening = f"{player_name} has overtaken {opponent_name}"
            ending = (
                f"and beating {opponent_name}'s time of "
                f"{opponent_time_text} by {gap_text}."
            )
        elif gap > old_gap:
            opening = f"{player_name} has increased the lead on {opponent_name}"
            ending = (
                f"now leading {opponent_name}'s time of "
                f"{opponent_time_text} by {gap_text}."
            )
        elif gap < old_gap:
            opening = (
                f"{player_name} has seen his lead over "
                f"{opponent_name} reduced"
            )
            ending = (
                f"now leading {opponent_name}'s time of "
                f"{opponent_time_text} by {gap_text}."
            )
        else:
            opening = f"{player_name} has maintained his lead over {opponent_name}"
            ending = (
                f"still leading {opponent_name}'s time of "
                f"{opponent_time_text} by {gap_text}."
            )

    else:
        if player_previously_led:
            opening = f"{player_name} has lost the lead to {opponent_name}"
            ending = (
                f"now trailing {opponent_name}'s time of "
                f"{opponent_time_text} by {gap_text}."
            )
        elif gap < old_gap:
            opening = f"{player_name} has closed the lead on {opponent_name}"
            ending = (
                f"now trailing {opponent_name}'s time of "
                f"{opponent_time_text} by {gap_text}."
            )
        elif gap > old_gap:
            opening = f"{player_name} has fallen further behind {opponent_name}"
            ending = (
                f"but now trailing {opponent_name}'s new personal best "
                f"time of {opponent_time_text} by {gap_text}."
            )
        else:
            opening = f"{player_name} has maintained the gap to {opponent_name}"
            ending = (
                f"still trailing {opponent_name}'s time of "
                f"{opponent_time_text} by {gap_text}."
            )

    return (
        f"{opening} on {track_name}, setting a new personal best of "
        f"{new_time_text}, beating his old time by {improvement_text}, "
        f"{ending}"
    )


# ==========================================
# CAMPAIGN CHECK
# ==========================================

def check_campaign(existing_maps_only=False):
    print()
    print("=" * 50)
    print("TRACKMANIA PB TRACKER")
    print("=" * 50)

    campaign, leaderboard_uid, maps = get_campaign()

    print(f"Campaign: {campaign['name']}")
    print(f"Tracks in campaign: {len(maps)}")

    saved_data = load_data()

    if (
        saved_data is None
        or saved_data.get("campaign_id") != CAMPAIGN_ID
    ):
        saved_data = {
            "campaign_id": CAMPAIGN_ID,
            "campaign_name": campaign["name"],
            "records": {},
        }

        print("Creating a new baseline.")
    else:
        print("Existing saved records loaded.")

    saved_data["campaign_name"] = campaign["name"]

    if existing_maps_only:
        maps_to_check = [
            track for track in maps
            if track["uid"] in saved_data["records"]
        ]
        print(
            f"TEST MODE: checking only the "
            f"{len(maps_to_check)} maps already in pb_data.json."
        )
    else:
        maps_to_check = maps

    for index, track in enumerate(maps_to_check, start=1):
        map_uid = track["uid"]
        track_name = track["name"]

        print(f"\n[{index}/{len(maps_to_check)}] Checking {track_name}...")

        if map_uid not in saved_data["records"]:
            saved_data["records"][map_uid] = {}

        saved_track = saved_data["records"][map_uid]

        try:
            current_records = find_player_records(
                leaderboard_uid,
                map_uid,
                saved_track,
            )

        except Exception as error:
            print(f"Track check failed: {error}")
            print("Keeping existing saved records.")
            continue

        # Keep a snapshot of the records before updating either player.
        old_records = {
            player_name: saved_track.get(player_name)
            for player_name in PLAYERS
        }

        for player_name in PLAYERS:
            current = current_records.get(player_name)

            if not current or current.get("time_ms") is None:
                print(
                    f"  {player_name}: not found; "
                    "keeping the existing saved PB unchanged."
                )
                continue

            new_time = current["time_ms"]
            old_record = old_records.get(player_name)

            if old_record is None:
                # First discovery inside the top 10,000 is treated as a new PB.
                # There is no known previous time, so do not invent an
                # improvement amount; report the discovered time and rank.
                short_track_name = (
                    f"{campaign['name'].split()[0]} {track['position']:02d}"
                )
                message = (
                    f"{player_name} has recorded a new personal best on "
                    f"{short_track_name}, entering the worldwide top 10,000 "
                    f"with a time of {format_pb_time(new_time)} "
                    f"(rank #{current['position']:,})."
                )

                print(
                    f"  NEWLY DISCOVERED TOP 10,000 PB! {player_name}: "
                    f"{format_time(new_time)} "
                    f"(position #{current['position']})"
                )

                if send_discord(message):
                    print("  Discord notification sent.")
                    saved_track[player_name] = current
                else:
                    print(
                        "  Notification was not sent; leaving this PB "
                        "unsaved so it can be rediscovered and notified."
                    )
                    saved_track.setdefault("_not_found_until", {})[
                        player_name
                    ] = time.time() + 24 * 60 * 60

            elif new_time < old_record["time_ms"]:
                old_time = old_record["time_ms"]
                old_position = old_record.get("position")
                new_position = current.get("position")

                improvement = old_time - new_time

                short_track_name = (
                    f"{campaign['name'].split()[0]} {track['position']:02d}"
                )

                message = build_pb_notification(
                    player_name=player_name,
                    track_name=short_track_name,
                    new_time=new_time,
                    old_time=old_time,
                    old_records=old_records,
                    current_records=current_records,
                )

                print(
                    f"  NEW PB! {player_name}: "
                    f"{format_time(new_time)}"
                )

                if send_discord(message):
                    print("  Discord notification sent.")
                    saved_track[player_name] = current

                else:
                    print(
                        "  Notification was not sent; keeping the old "
                        "PB so this improvement can be retried next check."
                    )

            else:
                # The PB did not improve. Update the saved rank so the next
                # lookup starts near the player's latest position.
                saved_track[player_name] = current

                print(
                    f"  {player_name}: "
                    f"{format_time(new_time)} "
                    f"(position #{current['position']}; no new PB)"
                )

        save_data(saved_data)

    print()
    print("Campaign check finished.")
    print("Saved PB data updated.")
    if existing_maps_only:
        print("TEST MODE finished; maps without saved data were skipped.")
    print("=" * 50)


# ==========================================
# MAIN LOOP
# ==========================================

def main():
    if not DISCORD_WEBHOOK_URL:
        print("ERROR: Discord webhook missing.")
        print("Check your existing .env file.")
        return

    if "--test-existing" in sys.argv:
        print("Running one test against maps already saved in pb_data.json.")
        check_campaign(existing_maps_only=True)
        print("\nTest complete. The tracker has not entered its 30-minute loop.")
        return

    if "--once" in sys.argv:
        print("Trackmania PB Tracker: running one scheduled check.")
        check_campaign()
        print("\nOne-time check completed successfully.")
        return

    print("Trackmania PB Tracker started.")
    print("Check interval: 30 minutes")
    print("Request delay: 3 seconds")
    print("Players: SpamShock and crisfer_96")
    print("Search mode: saved-rank directional search with fallback")

    while True:
        try:
            check_campaign()

        except KeyboardInterrupt:
            raise

        except Exception as error:
            print(f"\nTracker error: {error}")

        print()
        print("Next check will start in 30 minutes.")
        print("Press Ctrl+C to stop.")

        try:
            time.sleep(CHECK_INTERVAL)

        except KeyboardInterrupt:
            raise


if __name__ == "__main__":
    try:
        main()

    except KeyboardInterrupt:
        print("\nTracker stopped. Goodbye!")
