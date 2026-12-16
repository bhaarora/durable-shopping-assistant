"""Build src/shopassist/data/catalog.json from hand-written raw specs.

Every brand, product and number here is fictional. Run:
    python scripts/build_catalog.py
The enrichment step (shopassist.enrich) is the same code the tests check.
"""

from __future__ import annotations

import json
from pathlib import Path

from shopassist.enrich import enrich
from shopassist.models import Accessory, Phone, PhoneSpecs, Plan
from shopassist.taxonomy import OS, AccessoryCategory, DataNeed, Feature, PlanPerk, Tier

ROOT = Path(__file__).resolve().parents[1]

# id, name, brand, os, tier, price, year, rating,
# screen, hz, mah, watts, wireless, ip, drop_m, mp, sensor, zoom, chip,
# stylus, microsd, jack, dual_sim, parental, accessibility, updates
AND, IOS = OS.ANDROID, OS.IOS
FL, PR, MI, BU = Tier.FLAGSHIP, Tier.PREMIUM, Tier.MIDRANGE, Tier.BUDGET
T, F = True, False
PHONES = [
    ("aster-nova-9-ultra", "Aster Nova 9 Ultra", "Aster", AND, FL, 1299, 2026, 4.6, 6.8, 120, 5000, 45, T, 8, 1.2, 200, 4, 5, 95, T, F, F, T, 1, 2, 7),
    ("aster-nova-9-plus", "Aster Nova 9 Plus", "Aster", AND, PR, 999, 2026, 4.5, 6.7, 120, 4900, 45, T, 8, 1.0, 50, 3, 3, 92, F, F, F, T, 1, 2, 7),
    ("aster-nova-9", "Aster Nova 9", "Aster", AND, PR, 849, 2026, 4.5, 6.2, 120, 4000, 25, T, 8, 1.0, 50, 3, 3, 92, F, F, F, T, 1, 2, 7),
    ("aster-nova-9-lite", "Aster Nova 9 Lite", "Aster", AND, MI, 599, 2026, 4.3, 6.4, 120, 4500, 25, T, 7, 0.0, 50, 2, 3, 80, F, F, F, T, 1, 2, 7),
    ("aster-wave-6", "Aster Wave 6", "Aster", AND, MI, 449, 2026, 4.2, 6.6, 120, 5000, 25, F, 7, 0.0, 50, 2, 1, 65, F, T, F, T, 1, 1, 6),
    ("aster-wave-4", "Aster Wave 4", "Aster", AND, BU, 229, 2025, 4.0, 6.5, 90, 5000, 15, F, 4, 0.0, 50, 1, 1, 45, F, T, T, T, 1, 1, 4),
    ("aster-flex-fold-3", "Aster Flex Fold 3", "Aster", AND, FL, 1799, 2026, 4.4, 7.6, 120, 4400, 25, T, 4, 0.0, 50, 3, 3, 94, T, F, F, T, 1, 2, 7),
    ("borealis-peak-x-pro", "Borealis Peak X Pro", "Borealis", AND, FL, 1099, 2026, 4.7, 6.8, 120, 5050, 30, T, 8, 1.0, 50, 5, 5, 88, F, F, F, T, 2, 2, 7),
    ("borealis-peak-x", "Borealis Peak X", "Borealis", AND, PR, 799, 2026, 4.6, 6.3, 120, 4700, 27, T, 8, 1.0, 50, 4, 1, 86, F, F, F, T, 2, 2, 7),
    ("borealis-peak-x-mini", "Borealis Peak X Mini", "Borealis", AND, PR, 699, 2026, 4.5, 5.8, 120, 4000, 27, T, 8, 1.0, 50, 4, 2, 86, F, F, F, T, 2, 2, 7),
    ("borealis-peak-xa", "Borealis Peak XA", "Borealis", AND, MI, 499, 2026, 4.4, 6.1, 90, 4500, 18, T, 7, 0.0, 48, 3, 1, 70, F, F, F, T, 2, 2, 7),
    ("borealis-peak-fold", "Borealis Peak Fold", "Borealis", AND, FL, 1799, 2026, 4.3, 8.0, 120, 4650, 21, T, 8, 0.0, 48, 4, 5, 88, F, F, F, T, 2, 2, 7),
    ("cobalt-trek-x-pro", "Cobalt Trek X Pro", "Cobalt", AND, PR, 749, 2026, 4.3, 6.6, 120, 6500, 45, T, 8, 2.4, 108, 3, 2, 72, F, T, T, T, 1, 1, 5),
    ("cobalt-trek-r3", "Cobalt Trek R3", "Cobalt", AND, MI, 449, 2026, 4.3, 6.1, 90, 6000, 30, F, 8, 2.4, 48, 2, 1, 55, F, T, T, T, 2, 1, 5),
    ("cobalt-trek-mini", "Cobalt Trek Mini", "Cobalt", AND, MI, 399, 2025, 4.1, 5.5, 90, 4500, 18, F, 8, 1.8, 48, 2, 1, 50, F, T, T, T, 2, 1, 5),
    ("cobalt-trek-r2-lite", "Cobalt Trek R2 Lite", "Cobalt", AND, BU, 249, 2025, 4.0, 6.0, 60, 5500, 18, F, 8, 1.8, 13, 1, 1, 35, F, T, T, T, 2, 1, 4),
    ("dune-lite-5", "Dune Lite 5", "Dune", AND, BU, 179, 2026, 3.9, 6.5, 90, 5000, 18, F, 2, 0.0, 50, 1, 1, 40, F, T, T, T, 1, 1, 3),
    ("dune-lite-5-plus", "Dune Lite 5 Plus", "Dune", AND, BU, 249, 2026, 4.0, 6.7, 90, 5000, 25, F, 4, 0.0, 50, 1, 1, 48, F, T, T, T, 1, 1, 3),
    ("dune-max-7", "Dune Max 7", "Dune", AND, MI, 349, 2026, 4.1, 6.8, 120, 6000, 33, F, 5, 0.0, 64, 2, 1, 60, F, T, F, T, 1, 1, 4),
    ("dune-go-2", "Dune Go 2", "Dune", AND, BU, 129, 2025, 3.7, 6.1, 60, 4000, 10, F, 2, 0.0, 13, 1, 1, 25, F, T, T, F, 1, 1, 2),
    ("dune-stylo-3", "Dune Stylo 3", "Dune", AND, BU, 299, 2026, 4.0, 6.8, 90, 5000, 18, F, 4, 0.0, 50, 1, 1, 45, T, T, T, T, 1, 1, 3),
    ("ember-play-8-pro", "Ember Play 8 Pro", "Ember", AND, FL, 1049, 2026, 4.5, 6.8, 144, 6000, 80, T, 5, 0.0, 50, 3, 2, 99, F, F, T, T, 1, 1, 4),
    ("ember-play-8", "Ember Play 8", "Ember", AND, PR, 699, 2026, 4.4, 6.7, 144, 5500, 65, F, 5, 0.0, 50, 2, 1, 92, F, F, T, T, 1, 1, 4),
    ("ember-play-lite", "Ember Play Lite", "Ember", AND, MI, 429, 2026, 4.2, 6.6, 120, 5000, 45, F, 4, 0.0, 50, 2, 1, 78, F, F, T, T, 1, 1, 3),
    ("ember-mini-x", "Ember Mini X", "Ember", AND, PR, 649, 2026, 4.2, 5.9, 144, 4500, 65, F, 5, 0.0, 50, 2, 1, 93, F, F, T, T, 1, 1, 4),
    ("halo-16-pro-xl", "Halo 16 Pro XL", "Halo", IOS, FL, 1199, 2026, 4.7, 6.9, 120, 4700, 30, T, 8, 1.0, 48, 4, 5, 98, F, F, F, T, 2, 2, 7),
    ("halo-16-pro", "Halo 16 Pro", "Halo", IOS, FL, 999, 2026, 4.7, 6.3, 120, 3600, 30, T, 8, 1.0, 48, 4, 5, 98, F, F, F, T, 2, 2, 7),
    ("halo-16-plus", "Halo 16 Plus", "Halo", IOS, PR, 899, 2026, 4.6, 6.7, 60, 4300, 20, T, 8, 1.0, 48, 3, 1, 90, F, F, F, T, 2, 2, 7),
    ("halo-16", "Halo 16", "Halo", IOS, PR, 799, 2026, 4.6, 6.1, 60, 3500, 20, T, 8, 1.0, 48, 3, 1, 90, F, F, F, T, 2, 2, 7),
    ("halo-15", "Halo 15", "Halo", IOS, MI, 629, 2025, 4.5, 6.1, 60, 3350, 20, T, 8, 1.0, 48, 3, 1, 84, F, F, F, T, 2, 2, 6),
    ("halo-go-4", "Halo Go 4", "Halo", IOS, MI, 499, 2026, 4.3, 6.1, 60, 3300, 20, T, 7, 0.5, 48, 2, 1, 85, F, F, F, T, 2, 2, 6),
    ("lumen-easy-plus", "Lumen Easy Plus", "Lumen", AND, MI, 379, 2026, 4.3, 6.8, 90, 5500, 25, T, 7, 1.0, 50, 2, 1, 50, F, T, T, F, 1, 2, 5),
    ("lumen-easy-2", "Lumen Easy 2", "Lumen", AND, BU, 199, 2025, 4.1, 6.7, 60, 5000, 15, F, 5, 0.0, 13, 1, 1, 30, F, T, T, F, 1, 2, 3),
    ("lumen-junior", "Lumen Junior", "Lumen", AND, BU, 149, 2026, 4.2, 5.8, 60, 4500, 15, F, 8, 1.5, 13, 1, 1, 30, F, F, F, F, 2, 1, 4),
]

WIRELESS = [p[0] for p in PHONES if p[12]]
ALL = ["*"]
C = AccessoryCategory
ACCESSORIES = [
    ("armorline-rugged-trek", "Armorline Rugged Case (Trek series)", "Armorline", C.CASE, 39, 4.5, ["cobalt-trek-r3", "cobalt-trek-x-pro", "cobalt-trek-mini", "cobalt-trek-r2-lite"], [Feature.RUGGED]),
    ("armorline-rugged-halo16", "Armorline Rugged Case (Halo 16 series)", "Armorline", C.CASE, 49, 4.6, ["halo-16", "halo-16-plus", "halo-16-pro", "halo-16-pro-xl"], [Feature.RUGGED]),
    ("armorline-rugged-nova9", "Armorline Rugged Case (Nova 9 series)", "Armorline", C.CASE, 45, 4.5, ["aster-nova-9", "aster-nova-9-plus", "aster-nova-9-ultra", "aster-nova-9-lite"], [Feature.RUGGED]),
    ("armorline-rugged-peakx", "Armorline Rugged Case (Peak X series)", "Armorline", C.CASE, 45, 4.4, ["borealis-peak-x", "borealis-peak-x-pro", "borealis-peak-x-mini", "borealis-peak-xa"], [Feature.RUGGED]),
    ("clearview-slim-halo16", "Clearview Slim Case (Halo 16 series)", "Clearview", C.CASE, 29, 4.3, ["halo-16", "halo-16-plus", "halo-16-pro", "halo-16-pro-xl", "halo-15"], []),
    ("clearview-slim-nova9", "Clearview Slim Case (Nova 9 series)", "Clearview", C.CASE, 25, 4.2, ["aster-nova-9", "aster-nova-9-plus", "aster-nova-9-ultra"], []),
    ("kidsafe-bumper", "Kidsafe Bumper Case", "Kidsafe", C.CASE, 24, 4.4, ["lumen-junior", "halo-go-4", "dune-lite-5", "aster-wave-4", "borealis-peak-xa"], [Feature.RUGGED]),
    ("glassguard-tempered", "Glassguard Tempered Glass Protector", "Glassguard", C.SCREEN_PROTECTOR, 19, 4.4, [p[0] for p in PHONES if p[8] < 7.0], [Feature.RUGGED]),
    ("glassguard-privacy", "Glassguard Privacy Protector", "Glassguard", C.SCREEN_PROTECTOR, 29, 4.1, [p[0] for p in PHONES if p[3] == IOS or p[2] == "Aster"], []),
    ("voltway-65w", "Voltway 65W USB-C Charger", "Voltway", C.CHARGER, 39, 4.6, ALL, [Feature.FAST_CHARGING]),
    ("voltway-25w", "Voltway 25W USB-C Charger", "Voltway", C.CHARGER, 19, 4.3, ALL, []),
    ("voltway-magpad", "Voltway MagPad Wireless Charger", "Voltway", C.CHARGER, 49, 4.4, WIRELESS, [Feature.WIRELESS_CHARGING]),
    ("soundloop-buds-pro", "Soundloop Buds Pro", "Soundloop", C.EARBUDS, 179, 4.6, ALL, [Feature.WATER_RESISTANT, Feature.LONG_BATTERY]),
    ("soundloop-buds-lite", "Soundloop Buds Lite", "Soundloop", C.EARBUDS, 59, 4.1, ALL, []),
    ("soundloop-kids-buds", "Soundloop Kids Volume-Limited Buds", "Soundloop", C.EARBUDS, 39, 4.3, ALL, [Feature.RUGGED]),
    ("voltway-10k", "Voltway 10K Power Bank", "Voltway", C.POWER_BANK, 35, 4.4, ALL, [Feature.FAST_CHARGING]),
    ("voltway-20k-rugged", "Voltway 20K Rugged Power Bank", "Voltway", C.POWER_BANK, 69, 4.5, ALL, [Feature.RUGGED, Feature.LONG_BATTERY, Feature.WATER_RESISTANT]),
]

P = PlanPerk
PLANS = [
    ("plan-kestrel-5", "Kestrel 5", DataNeed.LIGHT, 40, 30, 5, [], 0),
    ("plan-kestrel-25", "Kestrel 25", DataNeed.MODERATE, 55, 40, 5, [P.HOTSPOT], 5),
    ("plan-unlimited", "Kestrel Unlimited", DataNeed.UNLIMITED, 65, 45, 10, [], 0),
    ("plan-unlimited-extra", "Kestrel Unlimited Extra", DataNeed.UNLIMITED, 80, 50, 10, [P.HOTSPOT, P.STREAMING], 30),
    ("plan-unlimited-world", "Kestrel Unlimited World", DataNeed.UNLIMITED, 95, 55, 10, [P.HOTSPOT, P.STREAMING, P.INTERNATIONAL], 60),
]


def build() -> dict:
    phones = []
    for row in PHONES:
        (pid, name, brand, os_, tier, price, year, rating, screen, hz, mah, watts, wireless, ip, drop, mp,
         sensor, zoom, chip, stylus, microsd, jack, dual, parental, access, updates) = row
        specs = PhoneSpecs(
            screen_in=screen, refresh_hz=hz, battery_mah=mah, charge_w=watts, wireless_charging=wireless,
            ip_rating=ip, drop_rated_m=drop, main_camera_mp=mp, camera_sensor_class=sensor,
            optical_zoom_x=zoom, chip_score=chip, stylus=stylus, microsd=microsd, headphone_jack=jack,
            dual_sim=dual, parental_suite=parental, accessibility_suite=access, update_years=updates,
        )
        phones.append(Phone(id=pid, name=name, brand=brand, os=os_, tier=tier, list_price=price,
                            release_year=year, rating=rating, specs=specs, features=enrich(specs)))
    accessories = [
        Accessory(id=a, name=n, brand=b, category=c, list_price=p, rating=r, compatible_with=comp, traits=t)
        for a, n, b, c, p, r, comp, t in ACCESSORIES
    ]
    plans = [
        Plan(id=i, name=n, data=d, price_first_line=p1, price_additional_line=p2, max_lines=m, perks=pk, hotspot_gb=h)
        for i, n, d, p1, p2, m, pk, h in PLANS
    ]
    return {
        "version": "2026.12.1",
        "note": "Synthetic catalog. All brands, products and prices are fictional.",
        "phones": [p.model_dump(mode="json") for p in phones],
        "accessories": [a.model_dump(mode="json") for a in accessories],
        "plans": [p.model_dump(mode="json") for p in plans],
    }


if __name__ == "__main__":
    out = ROOT / "src" / "shopassist" / "data" / "catalog.json"
    out.write_text(json.dumps(build(), indent=1) + "\n")
    print(f"wrote {out}")
