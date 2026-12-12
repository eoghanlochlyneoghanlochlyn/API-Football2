from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hooshball_name_translations import translate_competition, translate_team


def test_bsd_liverpool_id_resolves_to_english_liverpool():
    assert translate_team("Liverpool FC", 1) == "لیورپول"


def test_bsd_leeds_id_resolves_to_leeds_united():
    assert translate_team("Leeds United", 19) == "لیدز یونایتد"


def test_augbsurg_translation_accepts_provider_fc_prefix():
    assert translate_team("FC Augsburg") == "آگزبورگ"
    assert translate_team("Augsburg") == "آگزبورگ"


def test_known_source_name_translation_still_works():
    assert translate_team("Arsenal") == "آرسنال"


def test_exact_names_disambiguate_liverpool_clubs():
    assert translate_team("Liverpool") == "لیورپول"
    assert translate_team("Liverpool FC") == "لیورپول اروگوئه"


def test_missing_and_ambiguous_bsd_team_ids_have_direct_translations():
    assert translate_team("AS Roma", 65) == "آاس رم"
    assert translate_team("SSC Napoli", 62) == "ناپولی"
    assert translate_team("AEK Athens", 329) == "آاک آتن"
    assert translate_team("NEC Nijmegen", 171) == "نایمخن"
    assert translate_team("PSV Eindhoven", 115) == "پی‌اس‌وی آیندهوون"


def test_target_bsd_competition_ids_are_translated_directly():
    expected = {
        1: "لیگ برتر انگلیس",
        3: "لالیگا",
        4: "سری آ ایتالیا",
        5: "بوندسلیگا",
        6: "لیگ ۱ فرانسه",
        7: "لیگ قهرمانان اروپا",
        8: "لیگ اروپا",
        83: "لیگ کنفرانس اروپا",
    }
    for competition_id, persian in expected.items():
        assert translate_competition("wrong provider name", competition_id) == persian


def test_bsd_direct_translation_catalog_has_valid_entries():
    catalog = json.loads((ROOT / "src/assets/bsd_team_translations.json").read_text(encoding="utf-8"))
    assert len(catalog) == 172
    assert all(str(team_id).isdigit() and isinstance(name, str) and name for team_id, name in catalog.items())



if __name__ == "__main__":
    test_bsd_liverpool_id_resolves_to_english_liverpool()
    test_bsd_leeds_id_resolves_to_leeds_united()
    test_augbsurg_translation_accepts_provider_fc_prefix()
    test_known_source_name_translation_still_works()
    test_exact_names_disambiguate_liverpool_clubs()
    test_missing_and_ambiguous_bsd_team_ids_have_direct_translations()
    test_target_bsd_competition_ids_are_translated_directly()
    test_bsd_direct_translation_catalog_has_valid_entries()
    print("PASS: BSD team and competition translation tests")
