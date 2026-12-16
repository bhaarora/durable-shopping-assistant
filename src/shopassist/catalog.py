"""Read-only catalog access. Loaded once per worker process."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from shopassist.models import Accessory, Candidate, Guide, Phone, Plan
from shopassist.taxonomy import HAS_FEATURE, ProductType

DATA_DIR = Path(__file__).resolve().parent / "data"


class Catalog:
    def __init__(self, phones: list[Phone], accessories: list[Accessory], plans: list[Plan],
                 guides: list[Guide], version: str = "") -> None:
        self.version = version
        self.phones = phones
        self.accessories = accessories
        self.plans = plans
        self.guides = guides
        self._by_id: dict[str, Phone | Accessory | Plan] = {}
        for item in [*phones, *accessories, *plans]:
            if item.id in self._by_id:
                raise ValueError(f"duplicate catalog id {item.id}")
            self._by_id[item.id] = item
        self.brands = sorted({p.brand for p in phones} | {a.brand for a in accessories})

    # ---- lookups -------------------------------------------------------

    def get(self, item_id: str) -> Phone | Accessory | Plan | None:
        return self._by_id.get(item_id)

    def phone(self, item_id: str) -> Phone | None:
        item = self._by_id.get(item_id)
        return item if isinstance(item, Phone) else None

    def exists(self, item_id: str) -> bool:
        return item_id in self._by_id

    def all_ids(self) -> list[str]:
        return list(self._by_id)

    def name_of(self, item_id: str) -> str:
        item = self._by_id.get(item_id)
        return item.name if item else item_id

    def product_type_of(self, item_id: str) -> ProductType | None:
        item = self._by_id.get(item_id)
        if isinstance(item, Phone):
            return ProductType.PHONE
        if isinstance(item, Accessory):
            return ProductType.ACCESSORY
        if isinstance(item, Plan):
            return ProductType.PLAN
        return None

    # ---- name matching (used by the rules backend and by validators) ----

    @staticmethod
    def _norm(text: str) -> str:
        return re.sub(r"[^a-z0-9 ]+", " ", text.lower()).strip()

    def match_names(self, text: str) -> list[str]:
        """Longest-first match of product names inside free text."""
        t = f" {self._norm(text)} "
        found: list[tuple[int, str]] = []
        names = sorted(self._by_id.values(), key=lambda x: -len(x.name))
        taken: list[tuple[int, int]] = []
        for item in names:
            if isinstance(item, Plan):
                continue
            n = f" {self._norm(item.name)} "
            hit = False
            for short in (n, n.replace(f" {self._norm(getattr(item, 'brand', ''))} ", " ", 1)):
                core = short.strip()
                # a brand-less short name must look like a model ("nova 9", "trek mini"), not one word ("junior")
                if len(core) < 5 or hit or (short != n and " " not in core and not any(ch.isdigit() for ch in core)):
                    continue
                pos = t.find(short)
                while pos >= 0:
                    end = pos + len(short)
                    if not any(a < end and pos < b for a, b in taken):
                        taken.append((pos, end))
                        found.append((pos, item.id))
                        hit = True
                        break
                    pos = t.find(short, pos + 1)
        return [i for _, i in sorted(found)]

    # ---- rendering for the picker --------------------------------------

    def to_candidate(self, item_id: str, score: float = 0.0) -> Candidate:
        item = self._by_id[item_id]
        if isinstance(item, Phone):
            s = item.specs
            return Candidate(
                id=item.id, product_type=ProductType.PHONE, name=item.name, brand=item.brand,
                tier=item.tier, list_price=item.list_price, score=round(score, 4),
                features=sorted(f for f, v in item.features.items() if v >= HAS_FEATURE),
                facts={
                    "os": item.os.value, "screen": f"{s.screen_in} in, {s.refresh_hz} Hz",
                    "battery": f"{s.battery_mah} mAh, {s.charge_w} W charging",
                    "camera": f"{s.main_camera_mp} MP, sensor class {s.camera_sensor_class}/5, {s.optical_zoom_x}x optical",
                    "durability": f"IP rating water digit {s.ip_rating}, drop tested {s.drop_rated_m} m",
                    "software_updates": f"{s.update_years} years", "released": str(item.release_year),
                    "rating": f"{item.rating}/5",
                },
            )
        if isinstance(item, Accessory):
            return Candidate(
                id=item.id, product_type=ProductType.ACCESSORY, name=item.name, brand=item.brand,
                list_price=item.list_price, score=round(score, 4), features=sorted(item.traits),
                facts={"category": item.category.value, "rating": f"{item.rating}/5",
                       "fits": "most phones" if item.compatible_with == ["*"] else
                       ", ".join(self.name_of(i) for i in item.compatible_with[:6])},
            )
        assert isinstance(item, Plan)
        return Candidate(
            id=item.id, product_type=ProductType.PLAN, name=item.name, brand="",
            list_price=item.price_first_line, score=round(score, 4),
            facts={"data": item.data.value, "hotspot": f"{item.hotspot_gb} GB",
                   "perks": ", ".join(p.value for p in item.perks) or "none",
                   "max_lines": str(item.max_lines)},
        )


@lru_cache(maxsize=4)
def load_catalog(data_dir: str | None = None) -> Catalog:
    d = Path(data_dir) if data_dir else DATA_DIR
    raw = json.loads((d / "catalog.json").read_text())
    guides = [Guide(**g) for g in json.loads((d / "guides.json").read_text())]
    return Catalog(
        phones=[Phone(**p) for p in raw["phones"]],
        accessories=[Accessory(**a) for a in raw["accessories"]],
        plans=[Plan(**p) for p in raw["plans"]],
        guides=guides,
        version=raw.get("version", ""),
    )
