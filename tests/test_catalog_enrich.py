from shopassist.catalog import load_catalog
from shopassist.enrich import enrich
from shopassist.taxonomy import Feature


def test_catalog_ids_unique_and_complete():
    c = load_catalog()
    assert len(c.phones) >= 30 and len(c.accessories) >= 15 and len(c.plans) == 5
    for p in c.phones:
        assert set(p.features) == set(Feature), p.id
        assert all(0.0 <= v <= 1.0 for v in p.features.values())


def test_enrichment_is_reproducible():
    c = load_catalog()
    for p in c.phones:
        assert enrich(p.specs) == p.features, f"{p.id}: run scripts/build_catalog.py"


def test_accessory_compatibility_points_at_real_phones():
    c = load_catalog()
    for a in c.accessories:
        for pid in a.compatible_with:
            assert pid == "*" or c.phone(pid), (a.id, pid)


def test_rugged_rule_orders_drop_ratings():
    c = load_catalog()
    assert c.phone("cobalt-trek-r3").features[Feature.RUGGED] > c.phone("dune-lite-5").features[Feature.RUGGED]


def test_name_matching_prefers_longest():
    c = load_catalog()
    assert c.match_names("is the Halo 16 Pro XL better than the halo 16?") == ["halo-16-pro-xl", "halo-16"]
