import json
from datetime import date, datetime, time, timedelta
from itertools import chain

import pytest

import scan
from scan import Cache, Fare, Fetcher, Query, Route, detail_queries, fine_queries, overview_queries
from search import SearchError

pytest.importorskip("fli")
from sources import GoogleFlightsSource  # noqa: E402
from test_sources import google_row  # noqa: E402

TODAY = date(2026, 12, 23)
SETTINGS = {
    "titel": "Test",
    "von": ["FRA", "BER"],
    "nach": ["BKK,DMK", "HKT"],
    "abflug_von": "2027-02-01",
    "abflug_bis": "2027-03-31",
    "naechte_min": 14,
    "naechte_max": 22,
    "klassen": ["Economy", "Business"],
    "namen": {"FRA": "Frankfurt", "BKK": "Bangkok"},
}


def write_config(tmp_path, **changes):
    path = tmp_path / "scan.json"
    path.write_text(json.dumps({**SETTINGS, **changes}), encoding="utf-8")
    return path


def config(tmp_path, today=TODAY, **changes):
    return scan.load_config(write_config(tmp_path, **changes), today)


def query(day=1, nights=16, cabin="economy", origin="FRA", month=2, city=("BKK", "DMK")):
    out = date(2027, month, day)
    return Query(Route(cabin, origin, city), out, out + timedelta(days=nights))


def fare(price, minutes=600, stops=0, **changes):
    q = query(**changes)
    return Fare(q, price, minutes, stops, q.route.origin, "BKK", "Testair")


class FakeGoogle(GoogleFlightsSource):
    """Antwortet ohne Internet: Direktflug ab 700 €, mit Umstieg 100 € günstiger; im März 50 € teurer."""

    def __init__(self, fail=()):
        super().__init__()
        self.calls = []
        self.fail = set(fail)  # Nummern der Abrufe, die scheitern

    def page(self, request, pair, outbound=None):
        from fli.search._decoders import parse_flight_row

        from sources import _fli_journey

        self.calls.append((request, pair, outbound))
        if len(self.calls) in self.fail or -1 in self.fail:
            raise SearchError("Google bremst")
        day = pair[1] if outbound else pair[0]
        start = datetime.combine(day, time(10))
        origin, target = request.origins[0], request.destinations[0]
        if outbound:
            origin, target = target, origin
        price = 700 + 50 * (pair[0].month - 2) + (1500 if request.cabin == "business" else 0) + 20 * pair[0].weekday()
        if outbound:
            price = outbound.price
        rows = [
            google_row(price, [("CA", "1", origin, target, start, start + timedelta(hours=10), 600)]),
            google_row(price - 100, [
                ("TK", "2", origin, "IST", start, start + timedelta(hours=3), 180),
                ("TK", "3", "IST", target, start + timedelta(hours=6), start + timedelta(hours=16), 600),
            ]),
        ]
        items = [parse_flight_row(row) for row in rows]
        return [(item, _fli_journey(item)) for item in items], [600, 1050]


def run(tmp_path, source, monkeypatch, *arguments, **changes):
    waits = []
    monkeypatch.setattr(scan, "Fetcher", lambda say: Fetcher(say, sleep=waits.append))
    changes = {"abflug_von": f"{date.today() + timedelta(days=30)}", "abflug_bis": f"{date.today() + timedelta(days=65)}", **changes}
    code = scan.main(
        ["--config", str(write_config(tmp_path, **changes)), "--ziel", str(tmp_path / "ergebnis"), *arguments],
        make_source=lambda: source,
    )
    return code, waits


# --- Umfang --------------------------------------------------------------------

def test_config_moves_past_start_and_rejects_nonsense(tmp_path):
    assert config(tmp_path).depart_from == date(2027, 2, 1)
    assert config(tmp_path, today=date(2027, 3, 1)).depart_from == date(2027, 3, 2)  # wiederholter Scan
    for changes in ({"abflug_bis": "2026-12-01"}, {"naechte_min": 30}, {"abflug_von": "Februar"}, {"klassen": ["Luxus"]}):
        with pytest.raises(SearchError):
            config(tmp_path, **changes)
    with pytest.raises(SearchError, match="scan.beispiel.json"):
        scan.load_config(tmp_path / "gibtsnicht.json", TODAY)


def test_example_config_is_valid():
    example = json.loads((scan.HERE / "scan.beispiel.json").read_text(encoding="utf-8"))
    before = date.fromisoformat(example["abflug_von"]) - timedelta(days=30)
    c = scan.load_config(scan.HERE / "scan.beispiel.json", before)
    assert overview_queries(c) and set(c.names) >= {*c.origins, *chain(*c.destinations)}


def test_overview_compares_all_routes_on_the_same_dates(tmp_path):
    c = config(tmp_path)
    weeks, overview = scan.week_dates(c), overview_queries(c)
    assert len(weeks) == 9 and all(out.weekday() < 4 and back.weekday() < 4 for out, back in weeks)
    assert len({(back - out).days for out, back in weeks}) >= 4  # wechselnde Aufenthaltslängen
    assert all(14 <= (back - out).days <= 22 for out, back in weeks)
    assert len(overview) == len(set(overview)) == 3 * 2 * 2 * 2  # Termine × Klassen × Flughäfen × Städte
    assert {(q.out, q.back) for q in overview} == {weeks[1], weeks[4], weeks[7]}
    assert overview[0].route == Route("economy", "FRA", ("BKK", "DMK"))
    assert c.request(overview[0]).destinations == ["BKK", "DMK"]


def test_short_periods(tmp_path):
    c = config(tmp_path, abflug_von="2027-02-05", abflug_bis="2027-02-07", naechte_min=3, naechte_max=3)
    assert overview_queries(c) == []  # Fr–So: kein Montag bis Donnerstag
    c = config(tmp_path, abflug_bis="2027-02-04", naechte_min=5, naechte_max=5)
    assert {(q.out, q.back) for q in overview_queries(c)} == {(date(2027, 2, 2), date(2027, 2, 7))}
    assert scan.weekly_queries(c, [fare(500)]) == []


def test_best_routes_are_checked_every_week(tmp_path, monkeypatch):
    monkeypatch.setattr(scan, "BEST_ROUTES", 2)
    c = config(tmp_path)
    overview = [
        fare(900, day=2), fare(700, day=2, origin="BER"), fare(500, day=2, origin="BUD", minutes=2400, stops=1),
        fare(800, day=9), fare(750, day=9, origin="VIE"),  # Wien fehlt am ersten Termin
        fare(2500, day=2, cabin="business"),
    ]
    best = scan.best_routes(overview)
    assert [(r.cabin, r.origin) for r in best] == [("economy", "BER"), ("economy", "VIE"), ("business", "FRA")]
    weekly = scan.weekly_queries(c, overview)
    assert {(q.out, q.back) for q in weekly} == set(scan.week_dates(c)) - set(scan.compared_dates(c))
    assert len(weekly) == 6 * 3 and {q.out.month for q in weekly[:3 * 3]} == {2, 3}  # Monate früh gemischt
    assert not set(weekly) & set(overview_queries(c))


def test_fine_queries_surround_the_best_date_of_each_month(tmp_path):
    c = config(tmp_path)
    fast = fare(650, day=2)
    found = fine_queries(c, [fare(500, minutes=2400, stops=1, day=9, origin="BER"), fast, fare(900, day=16), fare(800, day=9, month=3)])
    assert {q.route.origin for q in found} == {"FRA"} and {q.out.month for q in found} == {2, 3}
    assert {(q.back - q.out).days for q in found if q.out == fast.query.out} == set(range(14, 23))
    assert {(q.back - q.out).days for q in found if q.back == fast.query.back} == set(range(14, 18))  # nicht vor dem 1.2.
    assert len(found) == 9 + 3 + 9 + 8


def test_most_pages_is_an_upper_limit(tmp_path, monkeypatch, capsys):
    source = FakeGoogle()
    assert run(tmp_path, source, monkeypatch)[0] == 0
    c = scan.load_config(tmp_path / "scan.json", date.today())
    assert len(source.calls) <= scan.most_pages(c) and f"höchstens {scan.most_pages(c)} Seitenabrufe" in capsys.readouterr().out


def test_detail_queries_take_best_mix_cheapest_and_direct():
    cheap_slow = fare(400, minutes=2400, stops=1, day=2)
    fast = fare(600, minutes=700, stops=1, day=3)
    direct = fare(800, minutes=590, day=4)
    assert set(detail_queries([cheap_slow, fast, direct])) == {cheap_slow.query, fast.query, direct.query}


# --- Tempo und Zwischenspeicher --------------------------------------------------

def test_fetcher_speeds_up_and_backs_off():
    waits, messages = [], []
    fetcher = Fetcher(messages.append, sleep=waits.append)
    fetcher.wait = 10
    for _ in range(20):
        assert fetcher.get(lambda: "Seite") == "Seite"
    assert waits[0] == 10 and waits[-1] == scan.MIN_WAIT == 3

    waits.clear()
    answers = iter([SearchError("gestört"), SearchError("gebremst"), "Seite"])

    def load():
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert fetcher.get(load) == "Seite"
    assert waits == [3, 3, 3, 30, 6]  # erst kurz, dann länger warten; danach langsamer weiter
    assert "bremst" in messages[-1]


def test_fetcher_skips_one_bad_page_but_gives_up_when_blocked():
    waits = []
    fetcher = Fetcher(lambda message: None, sleep=waits.append)

    def blocked():
        raise SearchError("Google bremst.")

    assert fetcher.get(blocked) is None
    assert fetcher.get(lambda: "Seite") == "Seite"
    with pytest.raises(SearchError, match="Zwischenstand"):
        while True:
            fetcher.get(blocked)
    assert fetcher.pages < 20


def test_cache_survives_abort_and_forgets_old_or_different_scans(tmp_path):
    c = config(tmp_path)
    path = tmp_path / "seiten.jsonl"
    Cache(path, c).add("seite", query(), ueblich=None, fluege=[[500.0, 600, 0, "FRA", "BKK", "Testair"]])
    path.write_text(path.read_text(encoding="utf-8") + '{"art": "halb', encoding="utf-8")  # Abbruch beim Schreiben
    again = Cache(path, c)
    assert again.has("seite", query()) and again.fares([query(), query(day=2)]) == [fare(500.0)]
    assert not again.has("seite", query(city=("BKK",)))
    assert not Cache(path, config(tmp_path, personen=2)).entries  # andere Preise
    Cache(path, c).add("seite", query(), ueblich=None, fluege=[])
    assert not Cache(path, c, now=datetime.now() + timedelta(days=3)).entries


# --- Ganzer Ablauf ---------------------------------------------------------------

def test_scan_writes_report_without_internet(tmp_path, monkeypatch, capsys):
    source = FakeGoogle(fail={5, 30, 31, 32})  # ein Aussetzer; Abruf 30 klappt auch im dritten Versuch nicht
    copy = tmp_path / "iCloud" / "Flugsuche" / "Flugpreise.html"
    code, waits = run(tmp_path, source, monkeypatch, "--kopie", str(copy))
    out = capsys.readouterr().out
    assert code == 0 and "Economy: beste Mischung" in out
    assert waits.count(30) == 1  # und kommt am Ende der Stufe noch einmal dran
    result = json.loads((tmp_path / "ergebnis" / "ergebnis.json").read_text(encoding="utf-8"))
    done, planned = result["aufwand"]["geplant"]
    assert done == planned == 8 * len(scan.week_dates(scan.load_config(tmp_path / "scan.json", date.today())))
    best = result["verbindungen"][-1]
    assert best["klasse"] == "economy" and best["rueckflug"]["fluege"] and best["link"].startswith("https://www.google.com/")
    assert all(week["direkt"]["preis"] - week["alle"]["preis"] == 100 for week in result["wochen"])

    page = (tmp_path / "ergebnis" / "index.html").read_text(encoding="utf-8")
    assert page.startswith("<!DOCTYPE html>") and "<script" not in page and copy.read_text(encoding="utf-8") == page
    assert "Frankfurt – Bangkok" in page and "üblich 600–1.050 €" in page and "Bei Google Flights öffnen" in page
    assert "Unvollständig" not in page and "Zuerst alle 4 Strecken an 3 Terminen" in page

    # Ein zweiter Start am selben Tag lädt nichts neu
    source.calls.clear()
    assert run(tmp_path, source, monkeypatch)[0] == 0 and not source.calls


def test_blocked_scan_keeps_partial_result(tmp_path, monkeypatch, capsys):
    source = FakeGoogle(fail=range(9, 1000))
    code, _ = run(tmp_path, source, monkeypatch)
    captured = capsys.readouterr()
    assert code == 1 and "Zwischenstand ist gespeichert" in captured.err
    assert "Unvollständig: Google hat erst 8 von" in (tmp_path / "ergebnis" / "index.html").read_text(encoding="utf-8")

    assert run(tmp_path, FakeGoogle(), monkeypatch)[0] == 0  # macht weiter
    assert "Unvollständig" not in (tmp_path / "ergebnis" / "index.html").read_text(encoding="utf-8")


def test_scan_without_any_result_writes_no_report(tmp_path, monkeypatch, capsys):
    assert run(tmp_path, FakeGoogle(fail={-1}), monkeypatch)[0] == 1
    assert "kein Bericht" in capsys.readouterr().err and not (tmp_path / "ergebnis" / "index.html").exists()


def test_plan_needs_no_requests(tmp_path, monkeypatch, capsys):
    source = FakeGoogle()
    assert run(tmp_path, source, monkeypatch, "--plan")[0] == 0
    assert "Seitenabrufe" in capsys.readouterr().out and not source.calls


def test_report_escapes_text(tmp_path, monkeypatch):
    run(tmp_path, FakeGoogle(), monkeypatch, titel="<b>Thailand</b>", namen={"FRA": "<i>Frankfurt</i>"})
    page = (tmp_path / "ergebnis" / "index.html").read_text(encoding="utf-8")
    assert "<b>Thailand" not in page and "<i>Frankfurt" not in page and "&lt;b&gt;Thailand" in page
