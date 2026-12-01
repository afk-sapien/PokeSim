"""Pokédex reference data assembled from the generated game tables.

Presentation only: no HTTP, emulator, or storage access. The web layer pairs
this reference with live Pokédex flags, the party, and the storage boxes.
"""
from __future__ import annotations

import json
from functools import lru_cache
from ..dex_links import links
from ..game_data import load
from ..pokemon import STAT_NAMES, TYPES, dv_rating, experience_details, stored_condition, stored_strength
from ..investment import assessment
from ..battle_power import battle_power
from ..ram import DEX_NAMES, MAP_NAMES, MOVES as MOVE_TABLE
from ..strategy_data import MOVES as MOVE_DETAILS, SPECIES

COLLECTION = load("collection.json")
EVOLUTIONS = {int(sid): rows for sid, rows in COLLECTION["evolutions"].items()}
VERSIONS = tuple(COLLECTION["versions"])
DEFAULT_VERSION = "red" if "red" in VERSIONS else VERSIONS[0]
GROWTH_LABELS = {"FAST": "Fast", "MEDIUM_FAST": "Medium fast", "MEDIUM_SLOW": "Medium slow", "SLOW": "Slow"}
METHOD_LABELS = {"grass": "Tall grass", "surf": "Surfing", "fish": "Fishing", "safari": "Safari Zone",
                 "static": "Standing encounter", "gift": "Gift", "trade": "In-game trade",
                 "fossil": "Fossil revival", "prize": "Game Corner prize"}
METHOD_ORDER = ("grass", "surf", "fish", "safari", "static", "gift", "trade", "fossil", "prize")


def title(raw: str) -> str:
    """Turn a disassembly constant such as MOON_STONE into readable text."""
    return str(raw).replace("_", " ").title()


def species_name(sid: int) -> str:
    """Display name for an internal species id, preferring the Pokédex spelling."""
    mon = SPECIES.get(sid)
    return DEX_NAMES.get(mon["dex"], title(mon["name"])) if mon else "Unknown"


def move_entry(move_id: int, level: int | None) -> dict:
    table = MOVE_TABLE.get(move_id, {})
    details = MOVE_DETAILS.get(move_id, {})
    # The disassembly spells the psychic type PSYCHIC_TYPE so it cannot collide with the move.
    type_name = (table.get("type") or TYPES.get(details.get("type"), "Normal")).removesuffix(" Type")
    return {"level": level, "name": table.get("name") or title(details.get("name", f"Move {move_id}")),
            "type": type_name,
            "power": table.get("power", details.get("power", 0)),
            "accuracy": details.get("accuracy"), "pp": details.get("pp")}


def evolution_step(sid: int, step: dict) -> dict:
    method, requirement = step["method"], step.get("requirement")
    label = (f"Level {requirement}" if method == "level"
             else title(requirement) if method == "item"
             else "Link trade" if method == "trade" else title(method))
    return {"dex": SPECIES.get(sid, {}).get("dex"), "name": species_name(sid),
            "method": method, "requirement": requirement, "label": label}


def locations(rows: list[dict]) -> list[dict]:
    """Group raw encounter rows into one line per place, method, and fishing rod."""
    grouped: dict[tuple, dict] = {}
    for row in rows:
        key = (row["map"], row["method"], row.get("rod"))
        place = grouped.setdefault(key, {
            "map": row["map"], "map_name": MAP_NAMES.get(row["map"], f"Map {row['map']}"),
            "method": row["method"], "method_label": METHOD_LABELS.get(row["method"], title(row["method"])),
            "rod": title(row["rod"]) if row.get("rod") else None, "levels": [],
            "gives": species_name(row["give"]) if row.get("give") else None,
            "item": title(row["item"]) if row.get("item") else None})
        if row.get("level"):
            place["levels"].append(row["level"])
    places = []
    for place in grouped.values():
        levels = sorted(place.pop("levels"))
        place["level_range"] = (f"Lv. {levels[0]}" if levels[0] == levels[-1] else f"Lv. {levels[0]}–{levels[-1]}") if levels else None
        places.append(place)
    places.sort(key=lambda place: (METHOD_ORDER.index(place["method"]) if place["method"] in METHOD_ORDER else len(METHOD_ORDER),
                                   place["map_name"]))
    return places


@lru_cache(maxsize=len(VERSIONS) or 1)
def reference(version: str = DEFAULT_VERSION) -> dict:
    """Every Pokédex entry for one game version, ordered by Pokédex number."""
    if version not in VERSIONS:
        raise ValueError(f"Unknown game version: {version}")
    sources = {int(sid): rows for sid, rows in COLLECTION["versions"][version].items()}
    entries = []
    for sid, mon in sorted(SPECIES.items(), key=lambda pair: pair[1]["dex"]):
        stats = dict(zip(STAT_NAMES, mon["stats"]))
        # A starting move that also appears in the learnset is listed once, as a starting move.
        moves = [move_entry(mid, None) for mid in mon["initial_moves"]]
        moves += [move_entry(mid, level) for level, mid in mon["learnset"] if mid not in mon["initial_moves"]]
        name = species_name(sid)
        entries.append({
            "dex": mon["dex"], "species": sid, "name": name,
            "types": list(dict.fromkeys(TYPES.get(t, "Unknown") for t in mon["types"])),
            "stats": stats, "total": sum(stats.values()),
            "catch_rate": mon["catch_rate"], "growth": GROWTH_LABELS.get(mon["growth"], title(mon["growth"])),
            "moves": moves, "hms": [MOVE_TABLE.get(mid, {}).get("name", title(str(mid))) for mid in mon["hms"]],
            "evolves_from": [evolution_step(parent, step) for parent, steps in EVOLUTIONS.items()
                             for step in steps if step["species"] == sid],
            "evolves_to": [evolution_step(step["species"], step) for step in EVOLUTIONS.get(sid, [])],
            "locations": locations(sources.get(sid, [])),
            "links": links(name, mon["dex"]),
        })
    return {"version": version, "count": len(entries), "entries": entries}


@lru_cache(maxsize=len(VERSIONS) or 1)
def reference_json(version: str = DEFAULT_VERSION) -> bytes:
    """The reference encoded once. It never changes while the process runs."""
    return json.dumps(reference(version), ensure_ascii=False, separators=(",", ":")).encode()


# Cut and Strength partners live in reachable grass and caves. Every wild Surf partner is behind water.
FIELD_MOVES = (57,)


def field_move_partners(game: dict) -> set[int]:
    """Species of the last stored partner able to use a field move the travelling party lacks.

    The gift Lapras is often the only Surf learner a run can reach without Surf, so trading it
    away before HM03 is taught leaves the adventure with no way forward.
    """
    stored = (game.get('storage') or {}).get('pokemon') or ()
    learns = lambda mon, move: move in SPECIES.get(mon['species'], {}).get('hms', ())
    keep = set()
    for move in FIELD_MOVES:
        # The party is never traded, so a learner travelling with it already secures the move.
        if any(move in (mon.get('moves') or ()) or learns(mon, move) for mon in game.get('party') or ()):
            continue
        partners = ([mon for mon in stored if move in (mon.get('moves') or ())]
                    or [mon for mon in stored if learns(mon, move)])
        if len(partners) == 1:
            keep.add(partners[0]['species'])
    return keep


def species_types(species):
    """Storage has no live type bytes, so display the species' permanent typing."""
    return list(dict.fromkeys(TYPES.get(kind, 'Unknown')
                              for kind in SPECIES.get(species, {}).get('types', ())))


def party_record(mon: dict, slot: int) -> dict:
    """One party member as the PC detail popup draws it: stats, Stat Power and its ceiling, Battle Power."""
    return {"dex": mon.get("dex"), "species": mon["species"], "name": mon["name"], "nick": mon["nick"],
            "level": mon["level"], "hp": mon["hp"], "max_hp": mon["max_hp"],
            "type_names": species_types(mon["species"]),
            "moves": mon.get("moves", ()), "dvs": mon.get("dvs", ()),
            "stat_exp": mon.get("stat_exp", ()),
            # Boxed rows carry their PP Ups too, so a party twin compares with a boxed one.
            "max_pp": mon.get("max_pp", ()),
            **({'trainer_id': mon['trainer_id']} if mon.get('trainer_id') is not None else {}),
            "experience": (mon.get("experience") or {}).get("total", 0),
            "experience_progress": mon.get("experience"), "move_details": mon.get("move_details", []),
            "status_label": mon.get("status_label"), "slot": slot, **strength(mon)}


def stored_record(mon: dict) -> dict:
    """One boxed Pokémon as the PC page lists it."""
    calculated = stored_strength(mon)
    return {**mon, "dex": SPECIES.get(mon["species"], {}).get("dex"),
            "type_names": species_types(mon["species"]),
            **stored_condition(mon, calculated["calculated_stats"]),
            "experience_progress": experience_details(
                mon.get("experience"), mon.get("level"),
                SPECIES.get(mon["species"], {}).get("growth")), **calculated, **assessment(mon),
            'battle_power': battle_power(mon)}


def strength(mon: dict) -> dict:
    """Stats, Stat Power and its level 100 ceiling, the DV odds and Battle Power of one record."""
    return {**stored_strength(mon), **assessment(mon), 'battle_power': battle_power(mon)}


def live_party(party: list[dict]) -> list[dict]:
    """The Live page's party with the fields the PC detail popup reads, so a partner opens complete.

    The Live record keeps its own fields, such as the experience progress the bay draws.
    """
    return [{**strength(mon), **dv_rating(mon), 'slot': slot + 1, **mon}
            if isinstance(mon, dict) and not mon.get('pending') else mon
            for slot, mon in enumerate(party)]


def live_status(game: dict | None, collection: dict | None = None, *, league_rewards=None, records=True) -> dict:
    """The parts of a snapshot a Pokédex reader needs, without the rest of the state payload.
    ``records=False`` gives each boxed Pokémon only its Pokédex number, for a page that never draws one."""
    # Only the fields the page reads: the planner's entries repeat on every poll.
    plan = {"plan": [{"dex": row.get("dex"), "species": row.get("species"),
                      "status": row.get("status"), "reason": row.get("reason")}
                     for row in (collection or {}).get("entries", [])],
            "phase": (collection or {}).get("phase", ""),
            "version": (collection or {}).get("version", DEFAULT_VERSION),
            "hunting": ((collection or {}).get("hunt") or {}).get("species"),
            "protected_species": [value for key, value in ((collection or {}).get("hunt") or {}).items()
                                  if key in ("species", "parent") and value]}
    if league_rewards is not None:
        from ..rewards import eligible_pool
        reward_dex = {SPECIES[sid]['dex'] for sid in eligible_pool(league_rewards)}
        for entry in plan['plan']:
            if entry['dex'] in reward_dex and entry['dex'] not in (game or {}).get('dex_owned', ()):
                entry.update(status='available', reason='Unlocked in the random League victory reward pool')
    if not game:
        return {"started": False, "owned": [], "seen": [], "party": [], "storage": None, **plan}
    plan["protected_species"] = sorted(set(plan["protected_species"]) | field_move_partners(game))
    storage = game.get("storage") or {}
    record = stored_record if records else lambda mon: {**mon, "dex": SPECIES.get(mon["species"], {}).get("dex")}
    return {
        "started": True,
        "owned": game.get("dex_owned", []), "seen": game.get("dex_seen", []),
        "player_name": game.get("player_name", ""), "playtime": game.get("playtime", ""),
        "party": [party_record(mon, slot + 1) for slot, mon in enumerate(game.get("party", []))],
        "storage": {**storage, "pokemon": [record(mon) for mon in storage.get("pokemon", [])]}
        if storage else None,
        # The Gen I copy left at the Day Care, drawn as a boxed one. Gen II has no such field yet.
        "daycare": record(game["daycare"]) if game.get("daycare") else None,
        **plan,
    }
