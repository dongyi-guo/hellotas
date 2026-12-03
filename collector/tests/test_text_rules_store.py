from conftest import HOBART

from hellotas_collector import rules
from hellotas_collector.extract import parse_when
from hellotas_collector.model import RawEvent
from hellotas_collector.store import Site, update_dates
from hellotas_collector.text import first_sentences, no_em_dash, url_key


def test_url_key_ignores_noise_but_keeps_event_ids():
    a = "https://events.humanitix.com/ict-awards-night?accesscode=STUDENT&utm_source=x"
    assert url_key(a) == url_key("http://events.humanitix.com/ict-awards-night/")
    one = "https://www.acs.org.au/cpd-education/event-detail.html?eventId=A1"
    two = "https://www.acs.org.au/cpd-education/event-detail.html?eventId=B2"
    assert url_key(one) != url_key(two)
    assert url_key(one) == url_key(one.replace("https://www.", "http://"))


def test_house_style_text():
    assert no_em_dash("Career Toolkit — Public Speaking") == "Career Toolkit, Public Speaking"
    assert no_em_dash("职业工具箱：找到你的声音——新晋专业人士", "zh") == "职业工具箱：找到你的声音，新晋专业人士"
    s = first_sentences("Happy November, SecTalkers! This month Ben will discuss email spoofing! There is no need to b")
    assert s == "This month Ben will discuss email spoofing."


def _ev(**kw):
    base = {"source": "t", "url": "https://x.org/e", "title": "Event",
            "start": parse_when("2026-11-20T18:00:00+11:00", HOBART)[0]}
    base.update(kw)
    ev = RawEvent(**base)
    ev.extra.setdefault("trust", "medium")
    return ev


def test_rules_on_the_events_the_team_chose():
    career = _ev(title="How to get a job in IT Support: skills, pathways and opportunities", online=True,
                 attendance="online", description="Explore careers in IT Support and hear how people found jobs.")
    assert rules.judge(career).score >= 60 and rules.type_for(career) == "webinar"
    assert "careers" in rules.topics_for(career)
    kids = _ev(title="LEGO SPIKE team challenge at Hobart Library", region="TAS",
               description="For kids aged 8 to 12 during the school holidays.")
    kids.extra["trust"] = "low"
    assert rules.judge(kids).score < 30
    interstate = _ev(title="ACS Tech: Sustainable Data Centres", region="WA", attendance="in_person",
                     location_name="Perth")
    assert rules.judge(interstate).score < 60
    sectalks = _ev(title="SecTalks Hobart - November - Just spoof the government?", region="TAS",
                   location_name="Mathers House", description="Social engineering and email spoofing.")
    sectalks.extra.update(trust="high", default_type="meetup")
    assert rules.type_for(sectalks) == "meetup"  # "SecTalks" is not the word "talks"
    assert "development" not in rules.topics_for(sectalks)


def test_an_event_already_on_the_site_is_recognised(site):
    s = Site(site, HOBART)
    same_link = _ev(url="http://acs.org.au/cpd-education/event-detail.html?eventId=TEST0001&utm_source=mail")
    assert s.match(same_link)[0].slug == "careers-webinar"
    # The same night listed on another site, with a slightly different title
    elsewhere = _ev(url="https://www.meetup.com/someone/events/999/",
                    title="Hobart Dev Night 2026 - Building Apps with AI & Analytics",
                    start=parse_when("2026-11-19T17:15:00+11:00", HOBART)[0])
    entry, how = s.match(elsewhere)
    assert entry.slug == "dev-night" and how == "same date, similar title"
    # Links under an archived event's references count too
    archived = _ev(url="https://www.linkedin.com/posts/someone_ai-meetup-activity-1/")
    assert s.match(archived)[0].kind == "archive"
    unrelated = _ev(title="Something else entirely", url="https://other.example/e")
    assert s.match(unrelated) == (None, "")


def test_dates_are_only_updated_on_files_the_collector_wrote(site):
    moved = _ev(start=parse_when("2027-03-02T17:30:00+11:00", HOBART)[0])
    hand_made = next(e for e in Site(site, HOBART).entries if e.slug == "careers-webinar")
    assert update_dates(hand_made, moved, HOBART) == []

    # The same file, written by the collector: only its start line changes, everything else stays as it was
    path = hand_made.path
    path.write_text(path.read_text(encoding="utf-8") + 'source: "acs"\n', encoding="utf-8")
    before = path.read_text(encoding="utf-8").splitlines()
    collector_made = next(e for e in Site(site, HOBART).entries if e.slug == "careers-webinar")
    assert update_dates(collector_made, moved, HOBART)
    after = path.read_text(encoding="utf-8").splitlines()
    assert len(after) == len(before)
    assert [b for a, b in zip(before, after, strict=True) if a != b] == ['start: "2027-03-02T17:30:00+11:00"']
