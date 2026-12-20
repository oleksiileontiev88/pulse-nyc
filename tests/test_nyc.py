import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import fetch


def test_parks_parse():
    rows = [{"title": "Jazz <b>night</b>", "startdate": "2026-12-21", "starttime": "2:30 pm",
             "coordinates": "40.66,-73.97", "location": "Bandshell"}, {"title": "no date"}]
    ev = fetch.parse_parks(rows)
    assert len(ev) == 1 and ev[0]["start"] == "2026-12-21T14:30" and ev[0]["cat"] == "music" and ev[0]["free"]


def test_permits_closure_and_geocache():
    rows = [{"event_id": "1", "event_name": "Parade", "event_type": "Parade", "event_borough": "Manhattan",
             "start_date_time": "2026-12-21T12:00:00.000", "event_location": "5th Avenue between 42 and 57",
             "street_closure_type": "Full Street Closure"},
            {"event_id": "2", "event_name": "x", "event_type": "Rigging Permit", "event_location": "A"}]
    cache = {"5th Avenue, Manhattan, New York": [40.75, -73.98]}
    ev = fetch.parse_permits(rows, cache, [0])
    assert len(ev) == 1 and ev[0]["closure"] and ev[0]["cat"] == "street"


def test_ticketmaster():
    data = {"_embedded": {"events": [{"id": "z", "name": "Concert", "dates": {"start": {"localDate": "2026-12-22", "localTime": "20:00:00"}},
            "priceRanges": [{"min": 45.0}], "_embedded": {"venues": [{"name": "MSG", "location": {"latitude": "40.75", "longitude": "-73.99"}}]}}]}}
    ev = fetch.parse_ticketmaster(data)
    assert ev[0]["start"] == "2026-12-22T20:00" and ev[0]["price"] == "от $45"
