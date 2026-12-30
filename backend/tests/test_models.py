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
        assert h_data["confidence_threshold"] == 0.80
        assert h_data["total_teams"] >= 10

        # 2. Recherche d'équipe (autocomplétion)
        res = client.get("/api/v1/teams/search", params={"q": "Arsenal"})
        assert res.status_code == 200
        found = res.json()
        assert len(found) >= 1
        team_id = found[0]["id"]

        # 3. 5 prochains matchs
        up = client.get(f"/api/v1/teams/{team_id}/upcoming")
        assert up.status_code == 200
        up_data = up.json()
        assert up_data["count"] >= 1
        first_match = up_data["matches"][0]
        assert len(first_match["top_scenarios"]) == 5
        assert "1x2" not in first_match["markets"]  # nommé one_x_two
        assert len(first_match["markets"]["one_x_two"]) == 3
        # Aucun message "pari sûr" ni "100 %"
        assert "pari sûr" not in first_match["explanation_fr"].lower()
        assert "100 %" not in first_match["explanation_fr"]

        # 4. Vérification du seuil >= 80 %
        if first_match["has_reliable_bet"]:
            assert first_match["best_bet"]["calibrated_probability"] >= 0.80
        else:
            assert "pas de pari assez fiable" in first_match["explanation_fr"].lower()

        # 5. Analyse détaillée
        mid = first_match["match_id"]
        detail = client.get(f"/api/v1/matches/{mid}/analysis")
        assert detail.status_code == 200

        # 6. Pari du jour (contrainte cote totale <= 5)
        daily = client.get("/api/v1/daily-picks")
        assert daily.status_code == 200
        d_data = daily.json()
        if d_data["main_combo"] is not None:
            assert d_data["main_combo"]["picks_count"] <= 10
            assert d_data["main_combo"]["combined_odds"] <= 5.0
            for p in d_data["main_combo"]["picks"]:
                assert p["pick"]["calibrated_probability"] >= 0.80

        # 7. Statistiques de l'app
        stats = client.get("/api/v1/stats")
        assert stats.status_code == 200
        s_data = stats.json()
        assert s_data["settled_predictions"] > 0
        assert len(s_data["by_competition"]) > 0
        assert len(s_data["by_market"]) > 0
        assert s_data["active_model"] is not None
