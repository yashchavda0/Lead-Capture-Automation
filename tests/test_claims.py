"""Two accounts on one PC never buy the same lead."""
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bot.claims import Claims  # noqa: E402
from bot.parser import Lead  # noqa: E402


def _lead(lid="501", title="Nitrile Gloves", city="Surat"):
    return Lead(lead_id=lid, title=title, text="", city=city)


def test_first_account_wins_second_is_told_who(tmp_path):
    main, acc2 = Claims(tmp_path, "main"), Claims(tmp_path, "acc2")
    assert main.claim(_lead()) == (True, "")
    assert acc2.claim(_lead()) == (False, "main")
    assert main.claim(_lead()) == (True, "")  # own claim again (retry) is fine


def test_same_buyer_under_new_id_is_taken(tmp_path):
    Claims(tmp_path, "main").claim(_lead("501"))
    ok, who = Claims(tmp_path, "acc2").claim(_lead("777"))
    assert (ok, who) == (False, "main")
    # the losing call left no half claim behind
    assert Claims(tmp_path, "acc3").claim(_lead("777", title="Other", city="Pune")) == (True, "")


def test_release_lets_the_other_account_try(tmp_path):
    main, acc2 = Claims(tmp_path, "main"), Claims(tmp_path, "acc2")
    main.claim(_lead())
    acc2.release(_lead())  # not acc2's claim: nothing happens
    assert acc2.claim(_lead())[0] is False
    main.release(_lead())
    assert acc2.claim(_lead()) == (True, "")


def test_odd_lead_ids_and_no_city_work(tmp_path):
    c = Claims(tmp_path, "main")
    assert c.claim(_lead("h:abc/def", city="")) == (True, "")
    c.done(_lead("h:abc/def", city=""), "captured")


def test_old_days_are_cleaned(tmp_path):
    old = tmp_path / (date.today() - timedelta(days=30)).strftime("%Y%m%d")
    old.mkdir()
    c = Claims(tmp_path, "main")
    c.claim(_lead())
    c.clean_old()
    assert not old.exists() and any(tmp_path.iterdir())
    shutil.rmtree(tmp_path, ignore_errors=True)
