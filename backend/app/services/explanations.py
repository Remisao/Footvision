"""Générateur d'explications honnêtes en français et anglais.

Par défaut : génération déterministe gratuite à partir des chiffres exacts du modèle.
En option : appel à l'API Claude UNIQUEMENT pour reformuler les chiffres déjà calculés
(Claude ne calcule et n'invente JAMAIS aucune probabilité).
"""

from typing import Optional, Tuple

import httpx

from app.config import get_settings

MOTIVATION_FR = {
    "title_race": "course au titre",
    "europe_race": "lutte pour l'Europe",
    "relegation_fight": "maintien",
    "lower_table": "bas de tableau",
    "mid_table": "milieu de tableau",
}
MOTIVATION_EN = {
    "title_race": "title race",
    "europe_race": "European qualification race",
    "relegation_fight": "relegation battle",
    "lower_table": "lower table",
    "mid_table": "mid-table",
}


def build_deterministic_explanations(
    home_name: str,
    away_name: str,
    lam: float,
    mu: float,
    home_ctx: dict,
    away_ctx: dict,
    h2h_count: int,
    h2h_hw: int,
    h2h_d: int,
    h2h_aw: int,
    best_bet_label_fr: str,
    best_bet_label_en: str,
    best_prob: float,
    has_reliable_bet: bool,
    odds_move_h: Optional[float] = None,
) -> Tuple[str, str]:
    """Construit une explication courte, factuelle et transparente (FR + EN)."""
    pct = round(best_prob * 100)
    elo_diff = home_ctx["elo_rating"] - away_ctx["elo_rating"]

    if elo_diff >= 80:
        elo_fr = f"{home_name} part avec un net avantage Elo (+{round(elo_diff)} pts)"
        elo_en = f"{home_name} holds a clear Elo edge (+{round(elo_diff)} pts)"
    elif elo_diff <= -80:
        elo_fr = f"{away_name} affiche un net avantage Elo (+{round(abs(elo_diff))} pts)"
        elo_en = f"{away_name} holds a clear Elo edge (+{round(abs(elo_diff))} pts)"
    else:
        elo_fr = f"Les niveaux Elo sont proches (écart de {round(elo_diff):+d} pts)"
        elo_en = f"Elo ratings are close (gap of {round(elo_diff):+d} pts)"

    form_fr = (
        f"Forme récente (5 matchs) : {home_ctx['form_5_points']:.1f} pts/match pour {home_name} "
        f"contre {away_ctx['form_5_points']:.1f} pour {away_name}."
    )
    form_en = (
        f"Recent form (last 5): {home_ctx['form_5_points']:.1f} pts/match for {home_name} "
        f"vs {away_ctx['form_5_points']:.1f} for {away_name}."
    )

    goals_fr = (
        f"Le modèle attend environ {lam:.2f} but(s) pour {home_name} et {mu:.2f} pour {away_name}."
    )
    goals_en = (
        f"The model expects roughly {lam:.2f} goal(s) for {home_name} and {mu:.2f} for {away_name}."
    )

    extras_fr = []
    extras_en = []
    if h2h_count >= 2:
        extras_fr.append(f"Sur les {h2h_count} dernières confrontations : {h2h_hw}V-{h2h_d}N-{h2h_aw}D.")
        extras_en.append(f"Last {h2h_count} head-to-head meetings: {h2h_hw}W-{h2h_d}D-{h2h_aw}L.")

    if odds_move_h is not None and abs(odds_move_h) >= 0.05:
        direction_fr = "baisse" if odds_move_h < 0 else "hausse"
        direction_en = "dropped" if odds_move_h < 0 else "drifted"
        extras_fr.append(f"La cote domicile a légèrement été en {direction_fr} ({odds_move_h:+.2f}).")
        extras_en.append(f"Home odds have slightly {direction_en} ({odds_move_h:+.2f}).")

    if has_reliable_bet:
        verdict_fr = f"Marché retenu : {best_bet_label_fr} (probabilité calibrée : {pct} %)."
        verdict_en = f"Top selection: {best_bet_label_en} (calibrated probability: {pct}%)."
    else:
        verdict_fr = (
            f"Pas de pari assez fiable : la meilleure option ({best_bet_label_fr}) "
            f"n'atteint que {pct} % (seuil minimal : 80 %)."
        )
        verdict_en = (
            f"No sufficiently reliable bet: the strongest option ({best_bet_label_en}) "
            f"only reaches {pct}% (minimum threshold: 80%)."
        )

    fr_text = " ".join([f"{elo_fr}.", form_fr, goals_fr] + extras_fr + [verdict_fr])
    en_text = " ".join([f"{elo_en}.", form_en, goals_en] + extras_en + [verdict_en])
    return fr_text, en_text


def maybe_polish_with_claude(facts_payload: dict, lang: str = "fr") -> Optional[str]:
    """Adaptateur optionnel Claude (jamais activé sans ANTHROPIC_API_KEY).

    Reçoit UNIQUEMENT les probabilités déjà calculées et demande un résumé prudent.
    """
    settings = get_settings()
    if not settings.anthropic_api_key.strip():
        return None

    system_prompt = (
        "Tu es un analyste football prudent et transparent. "
        "Rédige en 2 à 3 phrases courtes une explication basée STRICTEMENT sur les chiffres JSON fournis. "
        "N'invente aucune statistique ni blessure, ne modifie aucune probabilité, "
        "et n'écris jamais 'pari sûr' ni '100 %'."
    )
    try:
        with httpx.Client(timeout=12.0) as client:
            resp = client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": settings.anthropic_api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": settings.anthropic_model,
                    "max_tokens": 180,
                    "system": system_prompt,
                    "messages": [
                        {
                            "role": "user",
                            "content": f"Langue souhaitée : {lang}. Données du modèle : {facts_payload}",
                        }
                    ],
                },
            )
            resp.raise_for_status()
            data = resp.json()
            blocks = data.get("content") or []
            if blocks and blocks[0].get("type") == "text":
                return str(blocks[0]["text"]).strip()
    except Exception:
        return None
    return None
