from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hooshball_name_translations import translate_team


def test_bsd_liverpool_id_resolves_to_english_liverpool():
    # BSD ID 1 is Liverpool FC (England), while source ID 2219 is
    # Liverpool FC (Uruguay). IDs must be translated across namespaces.
    assert translate_team("Liverpool FC", 1) == "لیورپول"


def test_bsd_leeds_id_resolves_to_leeds_united():
    assert translate_team("Leeds United", 19) == "لیدز یونایتد"


def test_known_source_name_translation_still_works():
    assert translate_team("Arsenal") == "آرسنال"
