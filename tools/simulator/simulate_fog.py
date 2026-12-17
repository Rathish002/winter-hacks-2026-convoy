"""Demo replay: Rohan's Delhi train goes quiet in fog, then reports a big delay.
Sends signals to the API so the MonitorWorkflow escalates WATCH -> HEADS_UP -> ACT on screen.

Usage: python tools/simulator/simulate_fog.py <API_URL> <GROUP_ID> <INVITE_TOKEN> [member]
Tip: for the video, run the monitor manually between steps from the Step Functions console
instead of waiting 15 minutes for the schedule.
"""
import json
import sys
import time
import urllib.request

api, gid, token = sys.argv[1:4]
member = sys.argv[4] if len(sys.argv) > 4 else "rohan"
STEPS = [
    ("gps", {"delaySec": 40 * 60}, "Train leaves Delhi 40 min late"),
    ("checkin", {"status": "crawling"}, "Fog: pings stop, Rohan taps 'crawling'"),
    ("gps", {"delaySec": 190 * 60}, "Train reports 3 h 10 min late near Kota"),
    ("official", {"delaySec": 290 * 60}, "Official status: running 4 h 50 min late"),
]
for kind, extra, note in STEPS:
    body = json.dumps({"type": kind, "ts": int(time.time()), **extra}).encode()
    req = urllib.request.Request(f"{api}/groups/{gid}/journeys/{member}/signals", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "X-Invite-Token": token})
    print(note, "->", urllib.request.urlopen(req).status)
    input("Run the monitor (or wait for the next tick), then press Enter for the next step...")
