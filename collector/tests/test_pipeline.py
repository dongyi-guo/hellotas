from conftest import NOW, FakeFetcher, fixture

from hellotas_collector.config import load
from hellotas_collector.fetch import Blocked
from hellotas_collector.pipeline import Collector
from hellotas_collector.report import markdown
from hellotas_collector.store import yaml

SECTALKS_LISTING = "https://www.meetup.com/sectalks-hobart/events/"
SECTALKS_EVENT = "https://www.meetup.com/sectalks-hobart/events/317249458/"


def past_meetup():
    """A saved Meetup page for 11 December 2025, before NOW."""
    return {SECTALKS_LISTING: fixture("meetup_listing.html"), SECTALKS_EVENT: fixture("meetup_event.html")}


def future_meetup():
    """The same page with its date moved after NOW."""
    return {SECTALKS_LISTING: fixture("meetup_listing.html"),
            SECTALKS_EVENT: fixture("meetup_event.html").replace("2025-12-11", "2026-11-10")}


def collector(site, pages, **kwargs):
    kwargs.setdefault("images", False)
    return Collector(site, load(site / "collector" / "sources.yaml"), now=NOW, fetcher=FakeFetcher(pages),
                     use_ai=False, log=lambda *a: None, **kwargs)


def entry(site, proposal):
    return yaml().load((site / proposal.file_path).read_text(encoding="utf-8"))


def test_past_event_is_skipped(site):
    result = collector(site, past_meetup()).run(["sectalks-hobart"])
    assert result.found["sectalks-hobart"] == 1
    assert not result.added
    assert [s.why for s in result.skipped] == ["over"]


def test_new_event_then_never_again(site):
    result = collector(site, future_meetup()).run(["sectalks-hobart"])
    assert len(result.added) == 1, markdown(result)
    added = entry(site, result.added[0])
    assert added["source"] == "sectalks-hobart" and added["url"] == SECTALKS_EVENT

    # Second run: already listed
    again = collector(site, future_meetup()).run(["sectalks-hobart"])
    assert not again.added and any(s.why == "already listed" for s in again.skipped)

    # A maintainer deletes the file: the collector remembers it, and doesn't even open its page again
    (site / result.added[0].file_path).unlink()
    third = collector(site, future_meetup())
    assert not third.run(["sectalks-hobart"]).added
    assert SECTALKS_EVENT not in third.fetcher.asked


def test_dry_run_writes_nothing(site):
    before = sorted(p.name for p in (site / "data" / "happening").iterdir())
    result = collector(site, future_meetup(), dry_run=True).run(["sectalks-hobart"])
    assert len(result.added) == 1
    assert sorted(p.name for p in (site / "data" / "happening").iterdir()) == before
    assert not (site / "collector" / "ledger.yaml").exists()


def test_blocked_source_is_reported_not_fatal(site):
    pages = future_meetup()
    pages["https://careerify.tas.gov.au/events/tag/ict-events/list/?ical=1"] = Blocked("refuses automated visitors")
    result = collector(site, pages).run(["careerify", "sectalks-hobart"])
    assert "careerify" in result.errors
    assert len(result.added) == 1


# -- one link at a time (hellotas-collect suggest) ---------------------------------------------------------------

def test_linkedin_is_never_fetched(site):
    c = collector(site, {})
    result = c.suggest("https://www.linkedin.com/posts/someone_x-activity-1", pasted_text="")
    assert result.errors and not result.added
    assert c.fetcher.asked == []


def test_a_persons_suggestion_is_added_even_if_the_rules_are_unsure(site):
    url = "https://events.humanitix.com/ict-awards-night"
    result = collector(site, {url: fixture("humanitix_event.html")}).suggest(url, note="School of ICT's own night")
    assert len(result.added) == 1
    assert result.added[0].judgement.by == "person"


# -- every event gets a picture ---------------------------------------------------------------------------------

def _picture(path, colour):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (800, 450), colour).save(path, "JPEG")


def test_default_picture_when_the_organisers_cannot_be_downloaded(site):
    _picture(site / "static" / "images" / "default.jpg", "green")
    # Meetup's image hosts aren't in the fake fetcher, so the organiser's own picture can't be downloaded
    p = collector(site, future_meetup(), images=True).run(["sectalks-hobart"]).added[0]
    assert p.image_borrowed == "the site's default picture"
    assert (site / "static" / p.image_path.lstrip("/")).is_file()
    assert entry(site, p)["image"] == p.image_path


def test_organisers_previous_picture_comes_first(site):
    _picture(site / "static" / "images" / "default.jpg", "green")
    earlier = site / "static" / "images" / "happening" / "sectalks-october" / "sectalks-october-1.jpg"
    _picture(earlier, "black")
    (site / "data" / "happening" / "sectalks-october.yaml").write_text(
        'title:\n  en: "SecTalks Hobart October"\nstart: "2026-10-13T18:00:00+11:00"\nhost: "SecTalks Hobart"\n'
        'image: "/images/happening/sectalks-october/sectalks-october-1.jpg"\n'
        'url: "https://www.meetup.com/sectalks-hobart/events/1/"\nsource: "sectalks-hobart"\n', encoding="utf-8")
    p = collector(site, future_meetup(), images=True).run(["sectalks-hobart"]).added[0]
    assert p.image_borrowed == "the picture from sectalks-october"
    assert (site / "static" / p.image_path.lstrip("/")).read_bytes() == earlier.read_bytes()


def test_check_data_finds_events_without_pictures(site):
    from hellotas_collector.cli import main
    assert main(["--root", str(site), "check-data"]) == 1  # the test events' picture files aren't there
    for slug in ("careers-webinar", "dev-night"):
        _picture(site / "static" / "images" / "happening" / slug / f"{slug}-1.jpg", "white")
    assert main(["--root", str(site), "check-data"]) == 0
