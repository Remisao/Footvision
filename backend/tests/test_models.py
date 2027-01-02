"""Tests unitaires et de non-régression pour les modèles et l'API REST."""

import math

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.modeling.dixon_coles import DixonColesModel
from app.services.modeling.elo import EloTracker


def test_elo_updates_and_bounds():
    elo = EloTracker()
    assert elo.get(1) == 1500.0
    p_h, p_d, p_a = elo.predict_1x2_prior(1, 2)
    assert math.isclose(p_h + p_d + p_a, 1.0, rel_tol=1e-6)
    assert p_h > p_a  # Avantage domicile

    before_1 = elo.get(1)
    elo.update(1, 2, 3, 0, season="2026")
    assert elo.get(1) > before_1
    assert elo.get(2) < 1500.0


def test_dixon_coles_market_probabilities_sum_to_one():
    model = DixonColesModel()
    lam, mu = 1.9, 0.9
    out = model.derive_markets(lam, mu)
    m = out["markets"]

    assert math.isclose(sum(m["1x2"].values()), 1.0, rel_tol=1e-4)
    assert math.isclose(m["btts"]["YES"] + m["btts"]["NO"], 1.0, rel_tol=1e-4)
    assert math.isclose(m["over_under"]["O2.5"] + m["over_under"]["U2.5"], 1.0, rel_tol=1e-4)
    assert math.isclose(sum(m["total_goals_band"].values()), 1.0, rel_tol=1e-4)
    assert math.isclose(sum(out["ht_ft"].values()), 1.0, rel_tol=1e-4)
    assert len(out["scenarios"]) == 5
    # Les scénarios doivent être triés du plus probable au moins probable
    probs = [s["prob"] for s in out["scenarios"]]
    assert probs == sorted(probs, reverse=True)


def test_api_end_to_end():
    with TestClient(app) as client:
        # 1. Santé
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        h_data = health.json()
        assert h_data["status"] == "ok"
        assert h_data["confidence_threshold"] == 0.0
        assert h_data["total_teams"] >= 10

        # 2. Recherche d'équipe (autocomplétion)
        res = client.get("/api/v1/teams/search", params={"q": "Arsenal"})
        assert res.status_code == 200
        found = res.json()
        assert len(found) >= 1
        assert found[0]["upcoming_count"] >= 1
        assert found[0]["finished_count"] >= 1
        team_id = found[0]["id"]

        # 3. 5 prochains matchs + profil historique réel
        up = client.get(f"/api/v1/teams/{team_id}/upcoming")
        assert up.status_code == 200
        up_data = up.json()
        assert up_data["count"] >= 1
        assert len(up_data["recent_matches"]) >= 1
        assert up_data["team_profile"] is not None
        assert up_data["team_profile"]["total_finished"] >= 1
        first_match = up_data["matches"][0]
        assert len(first_match["top_scenarios"]) == 5
        assert "1x2" not in first_match["markets"]  # nommé one_x_two
        assert len(first_match["markets"]["one_x_two"]) == 3
        # Aucun message "pari sûr" ni "100 %"
        assert "pari sûr" not in first_match["explanation_fr"].lower()
        assert "100 %" not in first_match["explanation_fr"]

        # 4. Plus de blocage rigide à 80 % : meilleure option toujours affichée
        assert first_match["has_reliable_bet"] is True
        assert first_match["best_bet"] is not None
        assert "pas de pari assez fiable" not in first_match["explanation_fr"].lower()

        # 5. Analyse détaillée
        mid = first_match["match_id"]
        detail = client.get(f"/api/v1/matches/{mid}/analysis")
        assert detail.status_code == 200

        # 6. Pari du jour (sans plafond fixe de matchs ni cote min forcée, intervalle 5–15 gardé)
        daily = client.get("/api/v1/daily-picks")
        assert daily.status_code == 200
        d_data = daily.json()
        assert d_data["min_combined_odds"] is None
        assert d_data["max_combined_odds"] == 15.0
        assert d_data["max_daily_picks"] is None
        assert d_data["selection_strategy"] == "smart_ai_log_optimizer"
        if d_data["main_combo"] is not None:
            assert d_data["main_combo"]["combined_odds"] <= 15.0
        if d_data["safe_combo"] is not None:
            safe_probs = [p["pick"]["calibrated_probability"] for p in d_data["safe_combo"]["picks"]]
            assert safe_probs == sorted(safe_probs, reverse=True)

        # 7. Statistiques de l'app
        stats = client.get("/api/v1/stats")
        assert stats.status_code == 200
        s_data = stats.json()
        assert s_data["settled_predictions"] > 0
        assert len(s_data["by_competition"]) > 0
        assert len(s_data["by_market"]) > 0
        assert s_data["active_model"] is not None


def test_daily_combo_upgrades_toward_min_odds():
    from datetime import datetime, timezone
    from app.services.daily_picks import _build_smart_combo_for_range

    def make_candidate(mid: int):
        low_opt = {
            "market": "over_under", "selection": "O0.5", "label_fr": "Plus de 0.5",
            "label_en": "Over 0.5", "raw_probability": 0.92, "calibrated_probability": 0.92,
            "odds": 1.08, "odds_is_estimated": True, "confidence_tier": "high", "is_recommended": True,
        }
        hi_opt = {
            "market": "over_under", "selection": "O1.5", "label_fr": "Plus de 1.5",
            "label_en": "Over 1.5", "raw_probability": 0.82, "calibrated_probability": 0.82,
            "odds": 1.24, "odds_is_estimated": True, "confidence_tier": "high", "is_recommended": True,
        }
        return {
            "match_id": mid, "kickoff_at": datetime.now(timezone.utc),
            "competition_code": "PL", "competition_name": "Premier League", "competition_logo_url": None,
            "home_team": f"H{mid}", "home_team_logo_url": None, "away_team": f"A{mid}", "away_team_logo_url": None,
            "pick": low_opt, "eligible_options": [low_opt, hi_opt],
            "expected_home_goals": 1.8, "expected_away_goals": 0.9,
            "base_expl_fr": "Test. Marché retenu : Plus de 0.5 (92 %).",
            "base_expl_en": "Test. Top selection: Over 0.5 (92%).",
            "is_demo": True,
        }

    # 12 matchs avec option 1.24 (>= 80 %) -> atteint la zone [5.0 ; 15.0] sans forcer 12 matchs
    combo = _build_smart_combo_for_range(
        [make_candidate(i) for i in range(12)],
        target_min=5.0,
        max_odds=15.0,
        label="main",
        floor_tiers=(0.80, 0.72, 0.65, 0.58),
    )
    assert combo is not None
    assert combo["min_odds_met"] is True
    assert 5.0 <= combo["combined_odds"] <= 15.0
    assert combo["picks_count"] < 12
    assert all(p["pick"]["calibrated_probability"] >= 0.80 for p in combo["picks"])

    # Seulement 2 matchs -> impossible d'atteindre 5.0 -> sélection naturelle gardée
    small = _build_smart_combo_for_range(
        [make_candidate(i) for i in range(2)],
        target_min=5.0,
        max_odds=15.0,
        label="main",
        floor_tiers=(0.80, 0.72, 0.65, 0.58),
    )
    assert small is not None
    assert small["min_odds_met"] is False
    assert small["combined_odds"] < 5.0

    # Tests des intervalles : 15-25, 25-35 et 100+
    def make_rich_candidate(mid: int):
        opts = [
            {
                "market": "over_under", "selection": "O0.5", "label_fr": "Plus de 0,5",
                "label_en": "Over 0.5", "raw_probability": 0.90, "calibrated_probability": 0.90,
                "odds": 1.10, "odds_is_estimated": True, "confidence_tier": "high", "is_recommended": True,
            },
            {
                "market": "over_under", "selection": "O1.5", "label_fr": "Plus de 1,5",
                "label_en": "Over 1.5", "raw_probability": 0.72, "calibrated_probability": 0.72,
                "odds": 1.32, "odds_is_estimated": True, "confidence_tier": "moderate", "is_recommended": False,
            },
            {
                "market": "one_x_two", "selection": "1", "label_fr": "Victoire dom.",
                "label_en": "Home win", "raw_probability": 0.56, "calibrated_probability": 0.56,
                "odds": 1.72, "odds_is_estimated": True, "confidence_tier": "low", "is_recommended": False,
            },
        ]
        return {
            "match_id": mid, "kickoff_at": datetime.now(timezone.utc),
            "competition_code": "PL", "competition_name": "Premier League", "competition_logo_url": None,
            "home_team": f"H{mid}", "home_team_logo_url": None, "away_team": f"A{mid}", "away_team_logo_url": None,
            "pick": opts[0], "eligible_options": opts,
            "expected_home_goals": 1.8, "expected_away_goals": 0.9,
            "base_expl_fr": "Test. Option retenue : Plus de 0,5 (90 %).",
            "base_expl_en": "Test. Selected option: Over 0.5 (90%).",
            "is_demo": True,
        }

    rich = [make_rich_candidate(i) for i in range(14)]
    c15_25 = _build_smart_combo_for_range(rich, target_min=15.0, max_odds=25.0, label="range_15_25", floor_tiers=(0.65, 0.58, 0.50))
    assert c15_25 is not None and c15_25["min_odds_met"] is True
    assert 15.0 <= c15_25["combined_odds"] <= 25.0

    c25_35 = _build_smart_combo_for_range(rich, target_min=25.0, max_odds=35.0, label="range_25_35", floor_tiers=(0.58, 0.50, 0.45))
    assert c25_35 is not None and c25_35["min_odds_met"] is True
    assert 25.0 <= c25_35["combined_odds"] <= 35.0

    c100 = _build_smart_combo_for_range(rich, target_min=100.0, max_odds=None, label="high_100_plus", floor_tiers=(0.50, 0.42, 0.35))
    assert c100 is not None and c100["min_odds_met"] is True
    assert c100["combined_odds"] >= 100.0
    assert c100["real_combined_probability"] > 0.0



def test_openfootball_parser_and_aliases():
    from app.services.ingestion.football_data_co_uk import CO_UK_LEAGUE_CODES, EXTRA_LEAGUE_CODES
    from app.services.ingestion.football_data_org import _norm_name
    from app.services.ingestion.openfootball import parse_openfootball_txt

    sample = """= Scotland | Premiership 2026/27
# Dates    Fri Jul 31 2026 - Sat Apr 10 2027 (253d)

▪ 1st Phase - 20
Wed Dec 30
  19:45   Heart of Midlothian   v   Celtic
          St. Mirren   v   Rangers
Sat Jan 2 2027
  15:00   Dundee  2-1 (1-0)  Motherwell
                  (Joe Westley 23', Bradley Fink 40')
"""
    fixtures = parse_openfootball_txt(sample)
    assert len(fixtures) == 3
    assert fixtures[0]["kickoff_at"].year == 2026 and fixtures[0]["kickoff_at"].month == 12
    assert fixtures[0]["kickoff_at"].hour == 19 and fixtures[0]["kickoff_at"].minute == 45
    assert fixtures[1]["kickoff_at"].hour == 19 and fixtures[1]["kickoff_at"].minute == 45
    assert fixtures[2]["kickoff_at"].year == 2027 and fixtures[2]["kickoff_at"].month == 1
    assert fixtures[2]["home_name"] == "Dundee" and fixtures[2]["away_name"] == "Motherwell"

    # Vérifie les correspondances inter-sources clés
    assert _norm_name("Heart of Midlothian") == "hearts"
    assert _norm_name("İstanbul Başakşehir") == "buyuksehyr"
    assert _norm_name("Olympiakos Piraeus") == "olympiakos"
    assert _norm_name("FC Sankt Gallen") == "st gallen"
    assert _norm_name("CR Vasco da Gama") == "vasco"
    assert _norm_name("CR Flamengo") == _norm_name("Flamengo RJ") == "flamengo"
    assert _norm_name("CA Mineiro") == _norm_name("Atletico-MG") == "atletico mg"
    assert _norm_name("CA Paranaense") == _norm_name("Athletico-PR") == "athletico pr"
    assert _norm_name("PAE AEK") == _norm_name("AEK") == "aek"
    assert "SC0" in CO_UK_LEAGUE_CODES
    assert {"ARG", "NOR", "RUS", "BSA", "SWZ"}.issubset(EXTRA_LEAGUE_CODES.keys())


def test_betclic_odds_extraction_and_priority():
    from datetime import datetime, timedelta, timezone
    from app.models.db_models import OddsSnapshot
    from app.services.ingestion.odds_api import extract_event_odds
    from app.services.modeling.predictor import _compute_odds_map_and_move

    event = {
        "home_team": "Paris Saint Germain",
        "away_team": "Olympique de Marseille",
        "bookmakers": [
            {
                "key": "pinnacle",
                "markets": [
                    {
                        "key": "h2h",
                        "outcomes": [
                            {"name": "Paris Saint Germain", "price": 1.60},
                            {"name": "Draw", "price": 4.20},
                            {"name": "Olympique de Marseille", "price": 5.50},
                        ],
                    },
                    {
                        "key": "totals",
                        "outcomes": [
                            {"name": "Over", "price": 1.72, "point": 2.5},
                            {"name": "Under", "price": 2.18, "point": 2.5},
                            {"name": "Over", "price": 1.95, "point": 2.75},  # ligne asiatique ignorée
                        ],
                    },
                ],
            },
            {
                "key": "betclic_fr",
                "markets": [
                    {
                        "key": "h2h",
                        "outcomes": [
                            {"name": "Paris Saint Germain", "price": 1.54},
                            {"name": "Draw", "price": 4.10},
                            {"name": "Olympique de Marseille", "price": 5.20},
                        ],
                    },
                    {
                        "key": "totals",
                        "outcomes": [
                            {"name": "Over", "price": 1.68, "point": 2.5},
                        ],
                    },
                ],
            },
        ],
    }

    parsed = extract_event_odds(event, preferred_bookmaker="betclic_fr")
    by_key = {(q["market"], q["selection"]): q for q in parsed}
    # Betclic FR prioritaire sur h2h et O2.5
    assert by_key[("1x2", "H")] == {"market": "1x2", "selection": "H", "odds_value": 1.54, "bookmaker": "betclic_fr"}
    assert by_key[("1x2", "D")]["bookmaker"] == "betclic_fr"
    assert by_key[("over_under", "O2.5")]["odds_value"] == 1.68
    assert by_key[("over_under", "O2.5")]["bookmaker"] == "betclic_fr"
    # Repli EU uniquement pour U2.5 absent chez Betclic FR
    assert by_key[("over_under", "U2.5")]["odds_value"] == 2.18
    assert by_key[("over_under", "U2.5")]["bookmaker"] == "odds_api_eu_avg"
    # Quart de ligne asiatique ignoré
    assert ("over_under", "O2.75") not in by_key

    # Vérifie priorité Betclic + dérivation Double Chance + mouvement intra-bookmaker
    t0 = datetime.now(timezone.utc) - timedelta(hours=6)
    t1 = datetime.now(timezone.utc) - timedelta(hours=1)
    snaps = [
        OddsSnapshot(match_id=1, bookmaker="odds_api_eu_avg", market="1x2", selection="H", odds_value=1.90, captured_at=t1),
        OddsSnapshot(match_id=1, bookmaker="betclic_fr", market="1x2", selection="H", odds_value=1.60, captured_at=t0),
        OddsSnapshot(match_id=1, bookmaker="betclic_fr", market="1x2", selection="H", odds_value=1.50, captured_at=t1),
        OddsSnapshot(match_id=1, bookmaker="betclic_fr", market="1x2", selection="D", odds_value=4.00, captured_at=t1),
        OddsSnapshot(match_id=1, bookmaker="betclic_fr", market="1x2", selection="A", odds_value=5.50, captured_at=t1),
    ]
    latest, sources, move_h, move_a = _compute_odds_map_and_move(snaps, preferred_bookmaker="betclic_fr")
    assert latest[("1x2", "H")] == 1.50
    assert sources[("1x2", "H")] == "betclic_fr"
    assert sources[("double_chance", "1X")] == "betclic_fr_derived"
    assert latest[("double_chance", "1X")] == round(1.0 / (1.0 / 1.50 + 1.0 / 4.00), 2)
    assert math.isclose(move_h, -0.10, abs_tol=1e-6)
    assert move_a is None


def test_openfootball_world_results_parser():
    from app.services.ingestion.openfootball import OPENFOOTBALL_WORLD_CATALOG, parse_openfootball_results

    # Format world + saison à année unique (Gabon 2026) + club contenant des chiffres + [awarded] ignoré
    gabon_sample = """= Gabon | Championnat National D1 2026
# Date Sat Mar 07 2026 - Sat Jul 04 2026 (119d)

▪ Matchday 1
  Sat Mar 7 2026
           Stade Migovéen Lambaréné           v AS Mangasport Moanda                3-0 [awarded]
  Sat Mar 14
           AS Stade Mandji Port-Gentil        v FC 105 Libreville                   3-1
           AS Dikaki Fougamou                 v Bouenguidi Sport Koulamoutou        2-2 (1-0)
"""
    g_res = parse_openfootball_results(gabon_sample)
    assert len(g_res) == 2
    assert g_res[0]["kickoff_at"].year == 2026 and g_res[0]["kickoff_at"].month == 3
    assert g_res[0]["away_name"] == "FC 105 Libreville"
    assert (g_res[0]["home_goals"], g_res[0]["away_goals"]) == (3, 1)
    assert (g_res[1]["home_ht_goals"], g_res[1]["away_ht_goals"]) == (1, 0)

    # Format split season Côte d'Ivoire 2025/2026 + [cancelled] ignoré
    civ_sample = """= Ivory Coast | Ligue 1 2025/2026
▪ Matchday 30
  Sat May 23
           ASEC Mimosas                       v Olympique Sport Abobo               2-1
           Royal Club                         v Demo FC                             [cancelled]
"""
    c_res = parse_openfootball_results(civ_sample)
    assert len(c_res) == 1
    assert c_res[0]["kickoff_at"].year == 2026 and c_res[0]["kickoff_at"].month == 5
    assert c_res[0]["home_name"] == "ASEC Mimosas"

    # Format europe (République tchèque 2026/27)
    cz_sample = """= Czech Republic | First League 2026/27
Sat Jul 25 2026
  17:00   FK Teplice  3-1 (1-0)  Bohemians 1905
                  (Matej Pulkrab 20', 55')
"""
    cz_res = parse_openfootball_results(cz_sample)
    assert len(cz_res) == 1
    assert cz_res[0]["home_name"] == "FK Teplice" and cz_res[0]["away_name"] == "Bohemians 1905"
    assert (cz_res[0]["home_goals"], cz_res[0]["away_goals"]) == (3, 1)
    assert (cz_res[0]["home_ht_goals"], cz_res[0]["away_ht_goals"]) == (1, 0)

    # Vérifie que les 10 nouveaux pays demandés + extras clés sont au catalogue
    for code in ("ML1", "CI1", "ZA1", "CM1", "NG1", "GH1", "SN1", "MA1", "EG1", "DZ1", "SA1", "CO1", "CZ1"):
        assert code in OPENFOOTBALL_WORLD_CATALOG


def test_live_board_and_big_chance_alerts():
    from app.services.live_scores import detect_big_chance_alerts, parse_pitchapi_stat_periods

    # 1. Endpoint REST /api/v1/matches/live (sans clé PitchAPI -> honnête, aucune fausse alerte)
    with TestClient(app) as client:
        res = client.get("/api/v1/matches/live")
        assert res.status_code == 200
        body = res.json()
        assert body["live_feed_mode"] in ("pitchapi_live", "pitchapi_post_match", "football_data_delayed", "db_fallback")
        assert body["big_chance_alerts_supported"] is False
        assert all(m["big_chance_alerts"] == [] for m in body["matches"])
        bad = client.get("/api/v1/matches/live", params={"date": "not-a-date"})
        assert bad.status_code == 400

    # 2. Parsing réel des stats PitchAPI (null ignoré, jamais transformé en 0)
    periods = [
        {
            "period": "ALL",
            "groups": [
                {
                    "groupName": "Match overview",
                    "statisticsItems": [
                        {"name": "Ball possession", "home": "58%", "away": "42%"},
                        {"name": "Expected goals", "home": 1.85, "away": 0.62},
                        {"name": "Big chances", "home": 3, "away": 1},
                        {"name": "Corner kicks", "home": None, "away": None},
                    ],
                }
            ],
        }
    ]
    parsed_stats = parse_pitchapi_stat_periods(periods)
    by_key = {s["key"]: s for s in parsed_stats}
    assert by_key["possession"]["home_value"] == 58.0
    assert by_key["xg"]["home_value"] == 1.85
    assert by_key["big_chances"]["home_value"] == 3.0
    assert "corners" not in by_key

    # 3. Alerte "Grosse occasion pour Arsenal" sur événement explicite + hausse du compteur
    mkey = "unit-test-big-chance"
    first = detect_big_chance_alerts(
        match_key=mkey,
        home_team="Arsenal",
        away_team="Chelsea",
        stats=[{"key": "big_chances", "home_value": 1, "away_value": 0}],
        events=[],
        minute=15,
        now_mono=100.0,
    )
    assert first == []

    second = detect_big_chance_alerts(
        match_key=mkey,
        home_team="Arsenal",
        away_team="Chelsea",
        stats=[{"key": "big_chances", "home_value": 2, "away_value": 0}],
        events=[],
        minute=28,
        now_mono=160.0,
    )
    assert len(second) == 1
    assert second[0]["label_fr"] == "Grosse occasion pour Arsenal"
    assert second[0]["label_en"] == "Big chance for Arsenal"
    assert second[0]["minute"] == 28

    ev_alerts = detect_big_chance_alerts(
        match_key="unit-test-event",
        home_team="Lyon",
        away_team="Marseille",
        stats=[],
        events=[{"event_type": "big_chance", "team_side": "away", "minute": 61, "detail": "Big chance missed"}],
        now_mono=200.0,
        track_state=False,
    )
    assert len(ev_alerts) == 1
    assert ev_alerts[0]["label_fr"] == "Grosse occasion pour Marseille"


def test_logo_sitemap_parser_and_matching():
    from app.services.ingestion.logos import (
        _thesportsdb_country_matches,
        match_club_logo,
        parse_football_logos_sitemap,
    )

    sample_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
        xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">
  <url>
    <loc>https://football-logos.cc/algeria/js-kabylie/</loc>
    <image:image>
      <image:loc>https://assets.football-logos.cc/logos/algeria/700x700/js-kabylie--white.abc.png</image:loc>
      <image:title>JS Kabylie white Logo</image:title>
    </image:image>
    <image:image>
      <image:loc>https://assets.football-logos.cc/logos/algeria/700x700/js-kabylie.e0e98850.png</image:loc>
      <image:title>JS Kabylie Logo</image:title>
    </image:image>
  </url>
  <url>
    <loc>https://football-logos.cc/scotland/heart-of-midlothian/</loc>
    <image:image>
      <image:loc>https://assets.football-logos.cc/logos/scotland/700x700/hearts.1234.png</image:loc>
      <image:title>Heart of Midlothian Logo</image:title>
    </image:image>
  </url>
  <url>
    <loc>https://football-logos.cc/turkey/istanbul-basaksehir/</loc>
    <image:image>
      <image:loc>https://assets.football-logos.cc/logos/turkey/700x700/basaksehir.9999.png</image:loc>
      <image:title>Istanbul Basaksehir Logo</image:title>
    </image:image>
  </url>
</urlset>"""

    club_map, page_map = parse_football_logos_sitemap(sample_xml)
    assert "algeria/js-kabylie" in page_map
    # Évite la variante --white et sélectionne le logo principal
    assert match_club_logo("JS Kabylie", "JS Kabylie", "Algeria", [], club_map) == (
        "https://assets.football-logos.cc/logos/algeria/700x700/js-kabylie.e0e98850.png"
    )
    # Correspondances d'abréviations football-data.co.uk
    assert match_club_logo("Hearts", "Hearts", "Scotland", [], club_map) == (
        "https://assets.football-logos.cc/logos/scotland/700x700/hearts.1234.png"
    )
    assert match_club_logo("Buyuksehyr", "Buyuksehyr", "Turkey", [], club_map) == (
        "https://assets.football-logos.cc/logos/turkey/700x700/basaksehir.9999.png"
    )
    # Isolation par pays stricte : aucun mauvais logo cross-pays
    assert match_club_logo("JS Kabylie", "JS Kabylie", "France", [], club_map) is None
    assert _thesportsdb_country_matches("Ivory Coast", "Côte d'Ivoire") is True
    assert _thesportsdb_country_matches("South Sudan", "Saudi Arabia") is False


def test_football_crests_and_josearroyave_parsers():
    from app.services.ingestion.logos import (
        COUNTRY_TO_CRESTS_CC,
        _match_in_club_map,
        _thesportsdb_query_name,
        parse_football_crests_index,
        parse_josearroyave_tree,
    )

    assert "Cameroon" not in COUNTRY_TO_CRESTS_CC  # cam = Cambodge dans football-crests

    crests_idx = {
        "clubs/civ/asec-mimosas.png": "/clubs/civ/asec-mimosas.png",
        "clubs/nga/nga-remo-stars.webp": "/clubs/nga/nga-remo-stars.webp",
        "clubs/nga/remo-stars.png": "/clubs/nga/remo-stars.png",
        "clubs/nga/hist-jasper-united-123.png": "/clubs/nga/hist-jasper-united-123.png",
        "clubs/sco/st-mirren-fc.png": "/clubs/sco/st-mirren-fc.png",
        "clubs/sen/casa-sports.png": "/clubs/sen/casa-sports.png",
        "clubs/rsa/kaizer-chiefs.png": "/clubs/rsa/kaizer-chiefs.png",
    }
    cmap, _ = parse_football_crests_index(crests_idx)
    assert _match_in_club_map("ASEC Mimosas", "ASEC", ["civ"], [], cmap).endswith("clubs/civ/asec-mimosas.png")
    # Préfère .png à .webp
    assert _match_in_club_map("Remo Stars FC", "Remo Stars", ["nga"], [], cmap).endswith("clubs/nga/remo-stars.png")
    assert _match_in_club_map("St Mirren", "St Mirren", ["sco"], [], cmap).endswith("clubs/sco/st-mirren-fc.png")
    assert _match_in_club_map("Casa Sports (Ziguinchor)", "Casa Sports", ["sen"], [], cmap).endswith("clubs/sen/casa-sports.png")
    assert _match_in_club_map("Kaizer Chiefs", "Kaizer", ["rsa"], [], cmap).endswith("clubs/rsa/kaizer-chiefs.png")
    # Historique ignoré
    assert _match_in_club_map("Jasper United", "Jasper", ["nga"], [], cmap) is None

    jmap, _ = parse_josearroyave_tree([
        "logos/tanzania/Young_Africans.svg",
        "logos/tanzania/Tanzania_National_Team.svg",
        "logos/scotland/Aberdeen.svg",
        "logos/scotland/St._Mirren.svg",
    ])
    assert _match_in_club_map("Young Africans SC", "Young Africans", ["tanzania"], [], jmap).endswith("Young_Africans.svg")
    assert _match_in_club_map("Aberdeen", "Aberdeen", ["scotland"], [], jmap).endswith("Aberdeen.svg")
    assert _thesportsdb_query_name("Coton Sport FC Garoua") == "Coton Sport Garoua"


def test_browse_fixtures_endpoint():
    from datetime import datetime, timedelta, timezone
    from fastapi.testclient import TestClient
    from app.database import Base, SessionLocal, engine
    from app.main import app
    from app.models.db_models import Competition, Match, Team

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        comp = Competition(code="TST", name="Test League", country="Scotland", priority=2, region="Europe")
        h = Team(name="Alpha FC", short_name="Alpha", country="Scotland")
        a = Team(name="Beta FC", short_name="Beta", country="Scotland")
        db.add_all([comp, h, a])
        db.flush()

        now = datetime.now(timezone.utc)
        today_mid = datetime(now.year, now.month, now.day, 15, 0, tzinfo=timezone.utc)
        next_week = today_mid + timedelta(days=10)
        too_far = today_mid + timedelta(days=40)

        db.add_all([
            Match(competition_id=comp.id, season="2627", kickoff_at=today_mid, status="TIMED", home_team_id=h.id, away_team_id=a.id),
            Match(competition_id=comp.id, season="2627", kickoff_at=next_week, status="SCHEDULED", home_team_id=a.id, away_team_id=h.id),
            Match(competition_id=comp.id, season="2627", kickoff_at=too_far, status="SCHEDULED", home_team_id=h.id, away_team_id=a.id),
        ])
        db.commit()

        client = TestClient(app)
        resp = client.get(f"/api/v1/matches/browse?days=28&date={today_mid.strftime('%Y-%m-%d')}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["days"] == 28
        assert body["today_matches"] >= 1
        assert body["total_matches"] >= 2
        scot = next((c for c in body["countries"] if c["country"] == "Scotland"), None)
        assert scot is not None
        tst = next((l for l in scot["competitions"] if l["code"] == "TST"), None)
        assert tst is not None
        assert tst["today_count"] == 1
        assert tst["total_count"] == 2  # exclut le match à J+40
    finally:
        db.rollback()
        # Nettoyage propre des lignes de test
        from sqlalchemy import delete
        from app.models.db_models import Competition, Match, Team
        comp_row = db.query(Competition).filter_by(code="TST").first()
        if comp_row:
            db.execute(delete(Match).where(Match.competition_id == comp_row.id))
            db.execute(delete(Team).where(Team.name.in_(["Alpha FC", "Beta FC"])))
            db.delete(comp_row)
            db.commit()
        db.close()


def test_daily_picks_archive_and_grading():
    from datetime import datetime, timezone
    from fastapi.testclient import TestClient
    from sqlalchemy import delete
    from app.database import Base, SessionLocal, engine
    from app.main import app
    from app.models.db_models import Competition, DailyPickSnapshot, Match, Team
    from app.services.daily_picks import _grade_pick, _save_daily_snapshot, list_daily_picks_history, _load_snapshot_response

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    test_date = "2020-01-15"
    try:
        comp = Competition(code="ARC", name="Archive League", country="England", priority=5, region="Europe")
        h = Team(name="Arc Home", short_name="ArcH", country="England")
        a = Team(name="Arc Away", short_name="ArcA", country="England")
        db.add_all([comp, h, a])
        db.flush()

        ko = datetime(2020, 1, 15, 19, 0, tzinfo=timezone.utc)
        m1 = Match(competition_id=comp.id, season="1920", kickoff_at=ko, status="SCHEDULED", home_team_id=h.id, away_team_id=a.id)
        m2 = Match(competition_id=comp.id, season="1920", kickoff_at=ko, status="SCHEDULED", home_team_id=a.id, away_team_id=h.id)
        db.add_all([m1, m2])
        db.commit()

        # Enregistre un snapshot figé avant match
        def _item(mid, mkt, sel, lbl_fr, lbl_en, prob, odd):
            return {
                "match_id": mid, "kickoff_at": ko, "competition_code": "ARC", "competition_name": "Archive League",
                "competition_logo_url": None, "home_team": "ArcH", "home_team_logo_url": None,
                "away_team": "ArcA", "away_team_logo_url": None,
                "pick": {
                    "market": mkt, "selection": sel, "label_fr": lbl_fr, "label_en": lbl_en,
                    "raw_probability": prob, "calibrated_probability": prob, "odds": odd,
                    "odds_is_estimated": True, "odds_bookmaker": None, "confidence_tier": "high", "is_recommended": True,
                },
                "expected_home_goals": 1.6, "expected_away_goals": 0.9,
                "explanation_fr": "Explication FR", "explanation_en": "Explanation EN", "is_demo": True,
            }

        snap_payload = {
            "date": test_date, "status": "picks_found", "analyzed_matches_count": 2,
            "reliable_matches_count": 2, "data_mode": "demo",
            "main_combo": {
                "combined_odds": 2.40, "real_combined_probability": 0.56, "min_odds": 5.0,
                "max_odds": 15.0, "min_odds_met": False,
                "picks": [
                    _item(m1.id, "1x2", "H", "Victoire ArcH", "ArcH win", 0.70, 1.50),
                    _item(m2.id, "over_under", "O2.5", "Plus de 2,5 buts", "Over 2.5 goals", 0.80, 1.60),
                ],
            },
            "safe_combo": {
                "combined_odds": 1.50, "real_combined_probability": 0.70, "min_odds": None,
                "max_odds": 15.0, "min_odds_met": True,
                "picks": [_item(m1.id, "1x2", "H", "Victoire ArcH", "ArcH win", 0.70, 1.50)],
            },
        }
        assert _save_daily_snapshot(db, snap_payload) is not None

        # Match 1 gagné (2-1), Match 2 perdu (0-0)
        m1.status = "FINISHED"
        m1.home_goals = 2
        m1.away_goals = 1
        m2.status = "FINISHED"
        m2.home_goals = 0
        m2.away_goals = 0
        db.commit()

        loaded = _load_snapshot_response(db, test_date)
        assert loaded is not None and loaded["is_snapshot"] is True
        mc = loaded["main_combo"]
        assert mc["won_count"] == 1
        assert mc["lost_count"] == 1
        assert mc["combo_outcome"] == "lost"
        assert mc["picks"][0]["outcome_status"] == "won"
        assert mc["picks"][0]["actual_score"] == "2-1"
        assert mc["picks"][1]["outcome_status"] == "lost"
        assert mc["picks"][1]["actual_score"] == "0-0"
        assert loaded["safe_combo"]["combo_outcome"] == "won"

        # Match terminé mais sans stats cartons -> reste pending (jamais faussement annulé)
        st_cards, sc_cards, _ = _grade_pick(m1, "cards", "T_U4.5")
        assert st_cards == "pending" and sc_cards == "2-1"

        hist = list_daily_picks_history(db)
        entry = next((d for d in hist["days"] if d["date"] == test_date), None)
        assert entry is not None and entry["main"]["won_count"] == 1 and entry["main"]["lost_count"] == 1

        client = TestClient(app)
        resp = client.get("/api/v1/daily-picks/history")
        assert resp.status_code == 200
        assert any(d["date"] == test_date for d in resp.json()["days"])
    finally:
        db.rollback()
        db.execute(delete(DailyPickSnapshot).where(DailyPickSnapshot.target_date == test_date))
        comp_row = db.query(Competition).filter_by(code="ARC").first()
        if comp_row:
            db.execute(delete(Match).where(Match.competition_id == comp_row.id))
            db.execute(delete(Team).where(Team.name.in_(["Arc Home", "Arc Away"])))
            db.delete(comp_row)
        db.commit()
        db.close()


def test_smart_daily_picks_free_length_and_no_forced_min():
    from datetime import datetime, timezone
    from app.services.daily_picks import _build_smart_combo_for_range

    def _cand(mid: int, opts: list):
        ko = datetime(2027, 1, 5, 19, 0, tzinfo=timezone.utc)
        return {
            "match_id": mid,
            "match_obj": None,
            "kickoff_at": ko,
            "competition_code": "PL",
            "competition_name": "Premier League",
            "competition_logo_url": None,
            "home_team": f"H{mid}",
            "home_team_logo_url": None,
            "away_team": f"A{mid}",
            "away_team_logo_url": None,
            "pick": opts[0],
            "eligible_options": opts,
            "expected_home_goals": 1.6,
            "expected_away_goals": 1.0,
            "base_expl_fr": "Test FR.",
            "base_expl_en": "Test EN.",
            "is_demo": True,
        }

    def _opt(sel: str, prob: float, odd: float):
        return {
            "market": "1x2",
            "selection": sel,
            "label_fr": sel,
            "label_en": sel,
            "raw_probability": prob,
            "calibrated_probability": prob,
            "odds": odd,
            "odds_is_estimated": True,
            "odds_bookmaker": None,
            "confidence_tier": "moderate",
            "is_recommended": True,
        }

    # 1) 12 matchs solides : l'optimiseur choisit librement ~4-6 matchs efficaces dans [5, 15], pas 12 ni 20
    pool_12 = [
        _cand(i, [_opt("1X", 0.90, 1.05), _opt("H", 0.72, 1.45)])
        for i in range(1, 13)
    ]
    c_main = _build_smart_combo_for_range(pool_12, target_min=5.0, max_odds=15.0, label="main", floor_tiers=(0.72, 0.65, 0.58))
    assert c_main is not None
    assert 5.0 <= c_main["combined_odds"] <= 15.0
    assert c_main["picks_count"] == 5  # 1.45^5 = 6.41 (> 5.0) — beaucoup plus optimal que 12 matchs
    assert c_main["real_combined_probability"] > 0.19

    # 2) Plus de plafond à 20 matchs : 30 matchs avec cote 1.20 permettent d'atteindre 100+ (1.20^26 ≈ 114.5)
    pool_30 = [_cand(i, [_opt("H", 0.78, 1.20)]) for i in range(1, 31)]
    c_100 = _build_smart_combo_for_range(pool_30, target_min=100.0, max_odds=None, label="high_100_plus", floor_tiers=(0.50, 0.42))
    assert c_100 is not None
    assert c_100["picks_count"] > 20
    assert c_100["combined_odds"] >= 100.0

    # 3) Petite journée (2 matchs) : ne crashe pas et n'oblige pas à atteindre 5.0
    pool_2 = [_cand(1, [_opt("H", 0.75, 1.40)]), _cand(2, [_opt("H", 0.70, 1.50)])]
    c_small = _build_smart_combo_for_range(pool_2, target_min=5.0, max_odds=15.0, label="main", floor_tiers=(0.72, 0.65))
    assert c_small is not None
    assert c_small["picks_count"] == 2
    assert c_small["combined_odds"] == 2.10
    assert c_small["min_odds_met"] is False





