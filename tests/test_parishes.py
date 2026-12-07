"""Parish-name normalization (v0.2): datasets use different spellings of the CAOP names."""

from app.network.parishes import canonical_map, name_key

CAOP = ["Alcântara", "São Domingos de Benfica", "Parque das Nações", "Santa Maria Maior"]


def test_name_key_ignores_accents_case_and_spacing():
    assert name_key("Alcântara") == name_key("Alcantara") == name_key("  ALCANTARA ") == "alcantara"
    assert name_key("São Domingos de Benfica") == "sao domingos de benfica"
    assert name_key(None) == ""


def test_canonical_map_merges_variants_and_reports_unmatched():
    raw = ["Alcantara", "Alcântara", "Parque das NAÇÕES", "Lisboa Oriental"]
    mapping, unmatched = canonical_map(raw, CAOP)
    assert mapping["Alcantara"] == mapping["Alcântara"] == "Alcântara"
    assert mapping["Parque das NAÇÕES"] == "Parque das Nações"
    assert mapping["Lisboa Oriental"] is None and unmatched == ["Lisboa Oriental"]
