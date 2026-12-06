# Data sources

Hascone combines screenshot readers, equipment catalogs, probability tables and MapleScouter calculation/display modules.

Data sources retained in the individual catalog files:

- MapleScouter: https://maplescouter.com/en/input
- Flame tables: https://www.whackybeanz.com/calc/equips/flames
- Potential probabilities: https://brendonmay.github.io/cubingCalculator/
- Star Force reference: https://brendonmay.github.io/starforceCalculator/
- Equipment metadata/art: https://maplestorywiki.net/
- Character class/portrait: public Nexon GMS rankings and avatar CDN
- Boss crystal values (GMS v270, `src/bossing/data/bosses.json`): https://maplestorywiki.net/w/Intense_Power_Crystal (reviewed 2026-09-30)
- Boss categories, party limits and notable drop list (`src/bossing/data/`): MapleHub's boss tracker and diary, https://maplehub.app/ (reviewed 2026-09-30)
- Meso and Sol Erda Fragment icons (`web/meso.png`, `web/sol-erda-fragment.png`): MapleStory Wiki and maplestory.io item 4009547
- Boss portraits (`web/bosses/`): in-game Maple Guide art from https://maplestorywiki.net/w/Bosses (reviewed 2026-09-30)
- Boss drop item icons (`web/items/`): https://maplestory.io item icons, GMS v270
- OCR model: PaddleOCR PP-OCRv6 medium recognition (model README in `models/`)
- Item swap catalog (`src/itemswap/data/items.json`): base stats from the whackybeanz equipment API (`https://www.whackybeanz.com/api/getEquips/<group>/<class>`, the same 53 endpoints as the flame catalog), Astra secondary stages from the GMS (Non-KMS) tab of each item's maplestorywiki.net page, fetched 2026-10-28. Per-source URLs and SHA-256 hashes are in the file; `tools/build_swap_items.py` rebuilds it offline from the saved snapshot `tools/data/swap_items_snapshot.json.gz`. Stats the API lacks (IED, boss damage, add-ons, Black Heart's additional stats, star caps) and the items it lacks (Chaos Vellum Crusher, THE RED, Ghost Ship Exorcist, Sengoku Hakase Badge, Ren and Erel Light secondaries) are kept by hand in `src/itemswap/data/overlay.json` from the player's curated list and the wiki pages linked there. THE RED has no second source.
- Red Beryl rentals in the Item swap catalog (accessories, Infinite/Finite Red Beryl Rings, Arthur/Flash/Red Beryl Totems): stats and set effects from the GMS Red Beryl rental patch notes supplied by the player (listed accessory stats already include 20★). The fixed rental flame (85 main stat, 30 secondary stat, 5% all stat, 5 ATT/MATT; Xenon 30 STR / 30 DEX / 55 LUK) applies on both world types, as confirmed by the player; bonus potential applies on Interactive worlds only, per the patch notes. Special skill ring item stats (+4 all stat, +4 ATT/MATT at every skill level) from the maplestorywiki.net pages for Ring of Restraint, Continuous Ring, Totalling Ring, Risk Taker Ring and Weapon Jump S/D/I/L Ring, fetched 2026-12-05.
- Item swap set effects (`src/itemswap/data/set_effects.json`): tier bonuses from the maplestorywiki.net set pages (Boss Accessory, Pitched Boss, Dawn Boss, Brilliant Boss, Superior and Reinforced Gollux, and the per-job Root Abyss, AbsoLab, Arcane Umbra and Eternal pages), fetched 2026-12-05; where a parent set page differed from its job pages, the job pages were used. The Lucky Item rule (Genesis and Destiny weapons count as +1 piece toward each armor set with 3+ real pieces) was confirmed by the player; the wiki does not state it. Red Beryl and Red Beryl Totem set effects are from the rental patch notes. Afterlands Souvenir, Guild Castle Brooch and Antique Totem items and set effects are from their maplestorywiki.net set pages, fetched 2026-12-05.
- Item swap class emblems and newer classes: Lv. 100 class emblems come from the saved whackybeanz snapshot. Ren is that API's "len" group; its emblem is named Gold Sword Emblem after https://maplestorywiki.net/w/Emblem/Classes/Anima (the API's Gold Swordmaster Emblem is kept as an alias). Erel Light (Gold Knight Emblem, https://maplestorywiki.net/w/Emblem/Classes/Shine) and Lethe (Gold Summoner Emblem, https://maplestorywiki.net/w/Emblem/Classes/Demon) are not in the API and are kept by hand; their job branches are from https://maplestorywiki.net/w/Erel_Light and https://maplestorywiki.net/w/Lethe, fetched 2026-12-05. The wiki tables are not labeled per class, so the emblem names follow the tab order. Princess No secondaries use the GMS spelling "Princess No's" (the API's "Princess Nou's" stays an alias).
- Red Beryl rental icons (`web/items/rental/`): the five accessory and three totem icons from https://maplestorywiki.net/w/Red_Beryl_Set and https://maplestorywiki.net/w/Red_Beryl_Totem_Set, fetched 2026-12-05. The Finite and Infinite Red Beryl Ring icons are copies of the existing Ring of Restraint and Continuous Ring icons (`src/scouter/data/icons/seedring_restraint.png`, `seedring_continuos.png`), standing in for separate rental ring art. MapleStory game artwork belongs to Nexon.


Equipment reader templates were captured from GMS. Per-character flame weights can use MapleScouter stat efficiencies.

MapleScouter's `calculatedData.bossCuts` response format was observed on 2026-10-22. Current boss cards display the API's precomputed rates and scores; the archived boss catalog supplies names, portraits, and entry levels. Older responses retain the local damage/spline calculation. Compatibility tests use synthetic data rather than saved user calculations.

HEXA Stat I, II, and III icons (`src/scouter/data/icons/hexa-stat-*.png`) were cropped from the user's GMS HEXA Matrix window on 2026-09-28. MapleStory game artwork belongs to Nexon.

The Demon Slayer HEXA regression image (`tests/fixtures/demon_slayer_hexa.png`) is a cropped user-provided game window. Level 4 and 6 badge glyphs were extracted from the existing GMS 1366x768 HEXA fixture.

MapleScouter manual preset v1 interoperability: https://maplescouter.com/en/input (public preset importer and template reviewed 2026-09-27). tests/fixtures/scouter_preset_template.json is its public template, retained only for schema compatibility tests. On 2026-12-06 `doping.bossDmgRing` ("0") was added to it, matching a fresh MapleScouter export: its importer now rejects presets without it.
