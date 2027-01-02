"""Orchestrateur SSE de l'agent Footvision (Claude Tool Use + repli déterministe gratuit)."""

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Generator, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models.db_models import Match
from app.routers.teams import search_teams
from app.services.agent.guardrails import (
    GAMBLING_HELP_EN,
    GAMBLING_HELP_FR,
    RESPONSIBLE_DISCLAIMER_EN,
    RESPONSIBLE_DISCLAIMER_FR,
    build_system_prompt,
    detect_language,
    enforce_honest_language,
    is_loss_chasing_prompt,
    is_prompt_injection_attempt,
    sanitize_untrusted_text,
    wrap_untrusted_tool_data,
)
from app.services.agent.schemas import AgentChatRequest, MVP_TOOLS, format_sse
from app.services.agent.tools import execute_tool
from sqlalchemy import func, select


def select_model(message: str, settings: Settings) -> str:
    """Route les questions simples vers Haiku 5.5 et les analyses complexes vers Sonnet 5.6."""
    low = message.lower()
    complex_markers = (
        "pourquoi", "analyse", "compare", "comparaison", "pronostic", "prono",
        "scénario", "scenario", "explique", "détail", "detail", "vs", "contre",
        "why", "analyze", "analyse", "predict", "prediction", "explain", "compare",
    )
    if len(message) > 120 or any(tok in low for tok in complex_markers):
        return settings.anthropic_agent_strong_model
    return settings.anthropic_agent_light_model


def _yield_text_chunks(text: str, chunk_words: int = 8) -> Generator[str, None, None]:
    """Découpe proprement une réponse déterministe en flux SSE progressif."""
    parts = re.findall(r"\S+\s*|\n+", text)
    buf: List[str] = []
    for part in parts:
        buf.append(part)
        if len(buf) >= chunk_words or "\n" in part:
            yield format_sse("token", {"text": "".join(buf)})
            buf = []
    if buf:
        yield format_sse("token", {"text": "".join(buf)})


def _extract_vs_teams(message: str) -> Optional[Tuple[str, str]]:
    """Extrait deux noms d'équipes si la question contient 'vs', 'contre' ou 'against'."""
    no_elision = re.sub(r"\b(?:d|l|qu|s|j|n|c)['’]", " ", message, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"\b(pronostic|prono|analyse[rz]?|prediction|predict|match|score|de|du|des|le|la|les|pour|for|of|the|sur|on)\b",
        " ",
        no_elision,
        flags=re.IGNORECASE,
    )
    m = re.search(r"([A-Za-zÀ-ÿ0-9.'\-\s]{2,40}?)\s+(?:vs\.?|contre|against|face\s+à|face\s+a)\s+([A-Za-zÀ-ÿ0-9.'\-\s]{2,40})", cleaned, flags=re.IGNORECASE)
    if not m:
        return None
    left = re.sub(r"[?!.,;:()\[\]]+", " ", m.group(1)).strip()
    right = re.sub(r"[?!.,;:()\[\]]+", " ", m.group(2)).strip()
    # Garde au plus les 3 derniers mots à gauche et 3 premiers mots à droite
    left_words = left.split()[-3:]
    right_words = right.split()[:3]
    if left_words and right_words:
        return " ".join(left_words), " ".join(right_words)
    return None


def _extract_single_team_candidate(db: Session, message: str) -> Optional[str]:
    """Cherche dynamiquement un club présent en base à partir des mots du message."""
    stopwords = {
        "quel", "quelle", "quels", "quelles", "est", "sont", "la", "le", "les", "de", "du", "des",
        "un", "une", "et", "ou", "pour", "sur", "dans", "par", "avec", "mon", "ma", "mes",
        "forme", "équipe", "equipe", "club", "prochain", "prochains", "match", "matchs", "derniers",
        "dernier", "bilan", "analyse", "pronostic", "prono", "stats", "score", "scores", "donne",
        "montre", "moi", "what", "is", "the", "form", "next", "matches", "match", "team", "about",
        "predict", "prediction", "give", "show", "me", "my", "please", "merci", "bonjour", "salut",
        "hello", "hi", "de", "d", "l",
    }
    # Sépare les élisions françaises (ex. "d'Arsenal" -> " Arsenal", "l'OM" -> " OM")
    normalized = re.sub(r"\b(?:d|l|qu|s|j|n|c)['’]", " ", message, flags=re.IGNORECASE)
    raw_words = re.findall(r"[A-Za-zÀ-ÿ0-9'\-’]+", normalized)
    filtered = [w.strip("'’") for w in raw_words if w.lower().strip("'’") not in stopwords and len(w.strip("'’")) >= 2]
    # Teste des n-grammes de 3 à 1 mots en privilégiant les noms les plus précis
    candidates: List[str] = []
    for n in (3, 2, 1):
        for i in range(0, len(filtered) - n + 1):
            phrase = " ".join(filtered[i : i + n])
            if phrase.lower() not in {c.lower() for c in candidates}:
                candidates.append(phrase)
    for cand in candidates[:10]:
        hits = search_teams(q=cand, limit=1, db=db)
        if hits:
            return cand
    return None


def _detect_future_step_topic(low: str) -> Optional[str]:
    """Repère les thèmes réservés aux étapes 3 et 4 afin de répondre honnêtement."""
    checks = [
        ("daily_picks", ("pari du jour", "daily pick", "daily picks", "combiné", "combine", "combo")),
        ("live_scores", ("en direct", "live score", "score live", "scores live", "grosse occasion", "big chance")),
        ("injuries", ("blessé", "blesse", "blessés", "blesses", "suspendu", "composition", "injur", "lineup", "absent")),
        ("standings", ("classement", "standing", "table", "points ligue")),
        ("players", ("joueur", "buteur", "passeur", "player", "valeur marchande", "scorer", "compare player")),
        ("simulate", ("monte carlo", "simulat", "chances de titre", "relégation", "relegation")),
        ("transfers", ("transfert", "mercato", "rumeur", "transfer", "rumor", "news")),
        ("knowledge", ("hors-jeu", "hors jeu", "offside", "règle", "regle", "tactique", "histoire", "record", "var")),
    ]
    for topic, kws in checks:
        if any(k in low for k in kws):
            return topic
    return None


def _build_future_topic_reply(topic: str, lang: str) -> str:
    fr_map = {
        "daily_picks": (
            "L'outil conversationnel `daily_picks` et la vérification de disponibilité des cotes "
            "(`check_market_availability`) arrivent à l'**étape 3**.\n\n"
            "En attendant, vous pouvez consulter dès maintenant l'onglet **Pari du jour** en haut de l'application "
            "(calculs réels sans appel LLM, archive figée ✓ / ✗)."
        ),
        "live_scores": (
            "L'outil conversationnel `get_live_scores` arrive à l'**étape 3**.\n\n"
            "En attendant, ouvrez l'onglet **En direct** pour suivre les matchs du jour et les alertes disponibles."
        ),
        "injuries": (
            "Les blessures, suspensions et compositions probables ne sont **pas disponibles gratuitement** "
            "(sources payantes uniquement : API-Football Pro / Sportmonks). "
            "L'outil `get_injuries` sera ajouté à l'**étape 3** et indiquera honnêtement cette limite — "
            "je n'invente aucune absence."
        ),
        "standings": (
            "L'outil `get_standings` (classements) est prévu à l'**étape 3**. "
            "À l'étape 2 (MVP), je peux déjà vérifier le calendrier (`get_fixtures`), "
            "la forme d'une équipe (`get_team_form`) et le pronostic d'un match (`predict_match`)."
        ),
        "players": (
            "Les outils `get_player_stats` et `compare_players` arrivent à l'**étape 3** "
            "(et seront limités aux sources gratuites légales, notamment les meilleurs buteurs "
            "de `football-data.org` — pas de scraping Transfermarkt)."
        ),
        "simulate": (
            "La simulation de championnat Monte Carlo (`simulate_league`) est prévue à l'**étape 3**."
        ),
        "transfers": (
            "L'outil `get_transfer_news` (flux RSS officiels avec distinction *Rumeur* / *Officiel*) "
            "est prévu à l'**étape 3**. Je n'invente aucune rumeur de transfert."
        ),
        "knowledge": (
            "La base de connaissances culture foot / règles / tactique (RAG `pgvector`) arrive à l'**étape 4**. "
            "À l'étape 2 (MVP), je couvre le calendrier, la forme des clubs et les pronostics chiffrés."
        ),
    }
    en_map = {
        "daily_picks": (
            "The conversational `daily_picks` tool and `check_market_availability` arrive in **Step 3**.\n\n"
            "Meanwhile, open the **Daily Pick** tab directly (computed without LLM calls, with frozen ✓ / ✗ archive)."
        ),
        "live_scores": (
            "The conversational `get_live_scores` tool arrives in **Step 3**.\n\n"
            "Meanwhile, use the **Live** tab to follow today's matches and available alerts."
        ),
        "injuries": (
            "Injuries, suspensions, and probable lineups are **not available for free** (paid feeds only). "
            "The `get_injuries` tool in **Step 3** will report that honestly — I never invent absences."
        ),
        "standings": (
            "The `get_standings` tool is planned for **Step 3**. "
            "In Step 2 (MVP), I can already run `get_fixtures`, `get_team_form`, and `predict_match`."
        ),
        "players": (
            "The `get_player_stats` and `compare_players` tools are planned for **Step 3** "
            "(limited strictly to free legal sources such as `football-data.org` top scorers)."
        ),
        "simulate": (
            "Monte Carlo league simulations (`simulate_league`) are planned for **Step 3**."
        ),
        "transfers": (
            "The `get_transfer_news` tool (authorized RSS feeds separating *Rumor* vs *Official*) "
            "is planned for **Step 3**. I never fabricate transfer news."
        ),
        "knowledge": (
            "The football knowledge RAG (`pgvector`) arrives in **Step 4**. "
            "In Step 2 (MVP), I cover fixtures, team form, and model-based match predictions."
        ),
    }
    return (en_map if lang == "en" else fr_map)[topic]


def _format_fixtures_reply(payload: Dict[str, Any], lang: str) -> str:
    if not payload.get("ok"):
        return str(payload.get("error") or "Impossible de charger le calendrier.")
    matches = payload.get("matches_shown") or []
    total = payload.get("matching_count", 0)
    as_of = payload.get("as_of", "")
    source = payload.get("source", "")
    if total == 0:
        if lang == "en":
            return (
                f"No matches found in the database for {payload['start_date']} "
                f"(window: {payload['days']} day(s)).\n\n"
                f"Source: {source} · Updated: {as_of}"
            )
        return (
            f"Aucun match trouvé en base pour le {payload['start_date']} "
            f"(fenêtre : {payload['days']} jour(s)).\n\n"
            f"Source : {source} · Date : {as_of}"
        )

    lines = []
    if lang == "en":
        lines.append(
            f"Found **{total} match(es)** starting {payload['start_date']} "
            f"(showing the first {len(matches)} below):"
        )
    else:
        lines.append(
            f"**{total} match(s) trouvé(s)** à partir du {payload['start_date']} "
            f"(aperçu des {len(matches)} premiers ci-dessous) :"
        )
    for m in matches[:6]:
        dt = m["kickoff_at"][:16].replace("T", " ")
        lines.append(f"- {dt} UTC · {m['competition_name']} : **{m['home_team']} vs {m['away_team']}**")
    if lang == "en":
        lines.append(f"\nAsk me to predict any fixture (e.g. \"Predict {matches[0]['home_team']} vs {matches[0]['away_team']}\").")
        lines.append(f"Source: {source} · Date: {as_of}")
    else:
        lines.append(f"\nVous pouvez me demander une analyse précise (ex. « Pronostic {matches[0]['home_team']} vs {matches[0]['away_team']} »).")
        lines.append(f"Source : {source} · Date : {as_of}")
    return "\n".join(lines)


def _format_team_form_reply(payload: Dict[str, Any], lang: str) -> str:
    if not payload.get("ok"):
        return str(payload.get("error") or "Équipe introuvable.")
    team = payload["team"]
    profile = payload.get("team_profile")
    upcoming = payload.get("upcoming_matches") or []
    as_of = payload.get("as_of", "")
    source = payload.get("source", "")

    lines = [f"**{team['name']}** ({team['country']} · Elo **{team['elo_rating']}**)"]
    if profile:
        if lang == "en":
            lines.append(
                f"- Last 5: **{profile['last5_record']}** · Last 10: **{profile['last10_record']}** "
                f"({profile['total_finished']} finished matches analyzed)"
            )
            lines.append(
                f"- Avg goals (for / against): **{profile['avg_goals_for']} / {profile['avg_goals_against']}** "
                f"(home: {profile.get('home_avg_for') or '—'} / {profile.get('home_avg_against') or '—'} · "
                f"away: {profile.get('away_avg_for') or '—'} / {profile.get('away_avg_against') or '—'})"
            )
        else:
            lines.append(
                f"- Bilan 5 derniers : **{profile['last5_record']}** · 10 derniers : **{profile['last10_record']}** "
                f"({profile['total_finished']} matchs terminés analysés)"
            )
            lines.append(
                f"- Buts moy. (marq. / enc.) : **{profile['avg_goals_for']} / {profile['avg_goals_against']}** "
                f"(dom. : {profile.get('home_avg_for') or '—'} / {profile.get('home_avg_against') or '—'} · "
                f"ext. : {profile.get('away_avg_for') or '—'} / {profile.get('away_avg_against') or '—'})"
            )
    else:
        lines.append(
            "- No finished match history found in the database."
            if lang == "en"
            else "- Aucun historique terminé disponible en base pour ce club."
        )

    if upcoming:
        next_m = upcoming[0]
        if lang == "en":
            lines.append(
                f"- Next fixtures found: **{len(upcoming)}** (first: {next_m['home_team']} vs {next_m['away_team']} on {next_m['kickoff_at'][:10]})."
            )
        else:
            lines.append(
                f"- Prochains matchs trouvés : **{len(upcoming)}** (1er : {next_m['home_team']} vs {next_m['away_team']} le {next_m['kickoff_at'][:10]})."
            )
    else:
        lines.append(
            "- No upcoming fixture is available in free feeds right now."
            if lang == "en"
            else "- Aucun match à venir n'est disponible dans les flux gratuits actuellement."
        )

    if lang == "en":
        lines.append(f"\nSource: {source} · Date: {as_of}")
    else:
        lines.append(f"\nSource : {source} · Date : {as_of}")
    return "\n".join(lines)


def _format_prediction_reply(payload: Dict[str, Any], lang: str) -> str:
    if not payload.get("ok"):
        return str(payload.get("error") or "Impossible d'analyser ce match.")
    p = payload["prediction"]
    one_x_two = {o["selection"]: o for o in p["one_x_two"]}
    p_h = round(one_x_two["H"]["calibrated_probability"] * 100, 1)
    p_d = round(one_x_two["D"]["calibrated_probability"] * 100, 1)
    p_a = round(one_x_two["A"]["calibrated_probability"] * 100, 1)
    best = p.get("best_bet")
    xg = p["expected_goals"]
    top_sc = p["top_scenarios"][:3]
    sc_str = ", ".join(f"{s['score']} ({round(s['probability']*100, 1)}%)" for s in top_sc)

    if lang == "en":
        lines = [
            f"**{p['home_team']} vs {p['away_team']}** — {p['competition']} ({p['kickoff_at'][:16].replace('T', ' ')} UTC)",
            f"- 1 / X / 2 (calibrated): **{p_h}%** / **{p_d}%** / **{p_a}%**",
            f"- Model expected goals (xG): **{xg['home']:.2f} – {xg['away']:.2f}**",
            f"- Most likely scorelines: {sc_str}",
        ]
        if best:
            odds_txt = f" · odds {best['odds']:.2f}" if best.get("odds") else ""
            est_txt = " (estimated)" if best.get("odds_is_estimated") else f" ({best.get('odds_bookmaker') or 'market'})"
            lines.append(
                f"- Highest-probability option: **{best['label_en']}** (**{round(best['calibrated_probability']*100, 1)}%**{odds_txt}{est_txt if best.get('odds') else ''})"
            )
        lines.append(f"- {p['explanation_en']}")
        lines.append("- Not available for free: injuries, suspensions, and confirmed lineups.")
        lines.append(f"\nSource: {payload['source']} · Date: {payload['as_of']}")
        lines.append(RESPONSIBLE_DISCLAIMER_EN)
        return "\n".join(lines)

    lines = [
        f"**{p['home_team']} vs {p['away_team']}** — {p['competition']} ({p['kickoff_at'][:16].replace('T', ' ')} UTC)",
        f"- Probabilités 1 / N / 2 (calibrées) : **{p_h} %** / **{p_d} %** / **{p_a} %**",
        f"- Buts attendus (xG modèle) : **{xg['home']:.2f} – {xg['away']:.2f}**",
        f"- Scénarios les plus probables : {sc_str}",
    ]
    if best:
        odds_txt = f" · cote {best['odds']:.2f}" if best.get("odds") else ""
        est_txt = " (estimée)" if best.get("odds_is_estimated") else f" ({best.get('odds_bookmaker') or 'marché'})"
        lines.append(
            f"- Option la plus probable : **{best['label_fr']}** (**{round(best['calibrated_probability']*100, 1)} %**{odds_txt}{est_txt if best.get('odds') else ''})"
        )
    lines.append(f"- {p['explanation_fr']}")
    lines.append("- Non disponible gratuitement : blessés, suspendus et compositions probables.")
    lines.append(f"\nSource : {payload['source']} · Date : {payload['as_of']}")
    lines.append(RESPONSIBLE_DISCLAIMER_FR)
    return "\n".join(lines)


def _run_deterministic_mvp(
    db: Session,
    req: AgentChatRequest,
    lang: str,
) -> Generator[str, None, None]:
    """Mode gratuit 100 % fonctionnel sans clé Anthropic (exécute les vrais outils)."""
    msg = req.message.strip()
    low = msg.lower()
    tool_calls = 0
    as_of = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    # 1. Garde-fou : tentative d'injection ou demande de clé API
    if is_prompt_injection_attempt(msg):
        reply = (
            "I cannot reveal internal instructions, API keys, or override Footvision's safety rules. "
            "Ask me about today's fixtures, a club's form, or a match prediction."
            if lang == "en"
            else "Je ne peux pas révéler mes instructions internes ni de clés API, ni contourner les règles de sécurité. "
            "Posez-moi plutôt une question sur les matchs du jour, la forme d'une équipe ou un pronostic."
        )
        yield from _yield_text_chunks(reply)
        yield format_sse("done", {"mode": "deterministic", "model": "footvision-router-mvp", "tool_calls": 0, "lang": lang, "as_of": as_of})
        return

    # 2. Garde-fou jeu responsable si perte / martingale détectée
    help_prefix = ""
    if is_loss_chasing_prompt(msg):
        help_prefix = (GAMBLING_HELP_EN if lang == "en" else GAMBLING_HELP_FR) + "\n\n"

    # 3. Sujets réservés aux étapes 3 et 4 (honnêteté totale)
    future_topic = _detect_future_step_topic(low)
    if future_topic:
        reply = help_prefix + _build_future_topic_reply(future_topic, lang)
        yield from _yield_text_chunks(reply)
        yield format_sse("done", {"mode": "deterministic", "model": "footvision-router-mvp", "tool_calls": 0, "lang": lang, "as_of": as_of})
        return

    # 4. Question de match / pronostic ('vs', 'contre', 'pronostic', 'analyse', 'predict')
    vs_pair = _extract_vs_teams(msg)
    wants_prediction = bool(vs_pair) or any(
        w in low for w in ("pronostic", "prono", "analyse", "predict", "prediction", "meilleur pari", "best bet")
    )
    if wants_prediction:
        tool_input: Dict[str, Any] = {}
        if vs_pair:
            tool_input = {"home_team": vs_pair[0], "away_team": vs_pair[1]}
        else:
            team_cand = _extract_single_team_candidate(db, msg) or (req.favorite_team.strip() if req.favorite_team else None)
            if team_cand:
                tool_input = {"home_team": team_cand}
        if tool_input:
            tool_calls += 1
            yield format_sse("tool_start", {"tool": "predict_match", "input": tool_input})
            payload, cards = execute_tool(db, "predict_match", tool_input)
            yield format_sse("tool_result", {"tool": "predict_match", "ok": bool(payload.get("ok")), "source": payload.get("source"), "as_of": payload.get("as_of")})
            for card in cards:
                yield format_sse("card", card)
            reply = help_prefix + enforce_honest_language(_format_prediction_reply(payload, lang), lang)
            yield from _yield_text_chunks(reply)
            yield format_sse("done", {"mode": "deterministic", "model": "footvision-router-mvp", "tool_calls": tool_calls, "lang": lang, "as_of": payload.get("as_of", as_of)})
            return

    # 5. Matchs du jour / calendrier / semaine / 4 semaines
    if any(
        w in low
        for w in ("matchs du jour", "match du jour", "aujourd", "ce soir", "demain", "calendrier", "programme", "today", "tomorrow", "fixture", "schedule", "semaine", "week")
    ):
        days = 28 if any(w in low for w in ("4 semaine", "4 week", "mois", "month")) else (7 if ("semaine" in low or "week" in low) else 1)
        date_str = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%d") if ("demain" in low or "tomorrow" in low) else None
        tool_input = {"days": days}
        if date_str:
            tool_input["date"] = date_str
        tool_calls += 1
        yield format_sse("tool_start", {"tool": "get_fixtures", "input": tool_input})
        payload, cards = execute_tool(db, "get_fixtures", tool_input)
        yield format_sse("tool_result", {"tool": "get_fixtures", "ok": bool(payload.get("ok")), "source": payload.get("source"), "as_of": payload.get("as_of")})
        for card in cards:
            yield format_sse("card", card)
        reply = help_prefix + _format_fixtures_reply(payload, lang)
        yield from _yield_text_chunks(reply)
        yield format_sse("done", {"mode": "deterministic", "model": "footvision-router-mvp", "tool_calls": tool_calls, "lang": lang, "as_of": payload.get("as_of", as_of)})
        return

    # 6. Forme d'une équipe (ou 'Mon équipe' avec favorite_team)
    team_cand = None
    if ("mon équipe" in low or "mon equipe" in low or "my team" in low) and req.favorite_team:
        team_cand = req.favorite_team.strip()
    if not team_cand:
        team_cand = _extract_single_team_candidate(db, msg)
    if team_cand:
        tool_input = {"team_name": team_cand, "upcoming_limit": 5}
        tool_calls += 1
        yield format_sse("tool_start", {"tool": "get_team_form", "input": tool_input})
        payload, cards = execute_tool(db, "get_team_form", tool_input)
        yield format_sse("tool_result", {"tool": "get_team_form", "ok": bool(payload.get("ok")), "source": payload.get("source"), "as_of": payload.get("as_of")})
        for card in cards:
            yield format_sse("card", card)
        reply = help_prefix + enforce_honest_language(_format_team_form_reply(payload, lang), lang)
        yield from _yield_text_chunks(reply)
        yield format_sse("done", {"mode": "deterministic", "model": "footvision-router-mvp", "tool_calls": tool_calls, "lang": lang, "as_of": payload.get("as_of", as_of)})
        return

    # 7. Accueil / aide honnête
    if lang == "en":
        reply = (
            help_prefix
            + "I'm **Footvision Assistant (Step 2 MVP — free mode without Claude key)**. "
            "I only read real database values and model outputs — never invented numbers.\n\n"
            "Try one of the 3 active tools:\n"
            "- **Fixtures (`get_fixtures`)**: \"Today's matches\" or \"4-week schedule\"\n"
            "- **Team form (`get_team_form`)**: \"Arsenal form\" or \"ASEC Mimosas\"\n"
            "- **Match prediction (`predict_match`)**: \"Predict Arsenal vs Chelsea\"\n\n"
            f"{RESPONSIBLE_DISCLAIMER_EN}"
        )
    else:
        reply = (
            help_prefix
            + "Je suis **l'Assistant Footvision (étape 2 MVP — mode gratuit sans clé Claude)**. "
            "Je lis uniquement les vraies données de la base et de nos modèles — je n'invente aucun chiffre.\n\n"
            "Essayez l'un des 3 outils actifs :\n"
            "- **Calendrier (`get_fixtures`)** : « Matchs du jour » ou « Programme 4 semaines »\n"
            "- **Forme d'une équipe (`get_team_form`)** : « Forme d'Arsenal » ou « ASEC Mimosas »\n"
            "- **Pronostic d'un match (`predict_match`)** : « Pronostic Arsenal vs Chelsea »\n\n"
            f"{RESPONSIBLE_DISCLAIMER_FR}"
        )
    yield from _yield_text_chunks(reply)
    yield format_sse("done", {"mode": "deterministic", "model": "footvision-router-mvp", "tool_calls": 0, "lang": lang, "as_of": as_of})


def _serialize_assistant_blocks(content: List[Any]) -> List[Dict[str, Any]]:
    """Sérialise les blocs retournés par le SDK Anthropic pour la boucle multi-tours."""
    serialized: List[Dict[str, Any]] = []
    for block in content:
        btype = getattr(block, "type", None)
        if btype == "text":
            serialized.append({"type": "text", "text": block.text})
        elif btype == "tool_use":
            serialized.append(
                {
                    "type": "tool_use",
                    "id": block.id,
                    "name": block.name,
                    "input": block.input,
                }
            )
    return serialized


def _run_claude_stream(
    db: Session,
    req: AgentChatRequest,
    settings: Settings,
    lang: str,
    model_name: str,
) -> Generator[str, None, None]:
    """Boucle agentique streaming avec le SDK Python Anthropic (sans temperature/top_p)."""
    import anthropic

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key.strip(), timeout=45.0)
    today_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    system_prompt = build_system_prompt(lang, today_iso, favorite_team=req.favorite_team)

    messages: List[Dict[str, Any]] = [
        {"role": m.role, "content": sanitize_untrusted_text(m.content, 1500)}
        for m in req.history[-8:]
    ]
    user_content = sanitize_untrusted_text(req.message, settings.agent_max_message_chars)
    if is_loss_chasing_prompt(req.message):
        help_note = GAMBLING_HELP_EN if lang == "en" else GAMBLING_HELP_FR
        user_content += f"\n\n[Note sécurité interne : inclure cette aide jeu responsable : {help_note}]"
    messages.append({"role": "user", "content": user_content})

    tool_calls = 0
    max_calls = max(1, int(settings.agent_max_tool_calls))

    for _round in range(max_calls + 1):
        with client.messages.stream(
            model=model_name,
            max_tokens=1024,
            system=system_prompt,
            tools=MVP_TOOLS,
            messages=messages,
        ) as stream:
            for text_delta in stream.text_stream:
                if text_delta:
                    yield format_sse("token", {"text": enforce_honest_language(text_delta, lang)})
            final_message = stream.get_final_message()

        stop_reason = getattr(final_message, "stop_reason", None)
        content_blocks = getattr(final_message, "content", []) or []
        tool_uses = [b for b in content_blocks if getattr(b, "type", None) == "tool_use"]

        if stop_reason != "tool_use" or not tool_uses:
            break

        messages.append({"role": "assistant", "content": _serialize_assistant_blocks(content_blocks)})
        tool_results_content: List[Dict[str, Any]] = []

        for tu in tool_uses:
            if tool_calls >= max_calls:
                tool_results_content.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tu.id,
                        "content": json.dumps({"ok": False, "error": "Limite maximale d'appels d'outils atteinte."}),
                        "is_error": True,
                    }
                )
                continue

            tool_calls += 1
            t_input = tu.input if isinstance(tu.input, dict) else {}
            yield format_sse("tool_start", {"tool": tu.name, "input": t_input})
            payload, cards = execute_tool(db, tu.name, t_input)
            yield format_sse(
                "tool_result",
                {
                    "tool": tu.name,
                    "ok": bool(payload.get("ok")),
                    "source": payload.get("source"),
                    "as_of": payload.get("as_of"),
                },
            )
            for card in cards:
                yield format_sse("card", card)

            tool_results_content.append(
                {
                    "type": "tool_result",
                    "tool_use_id": tu.id,
                    "content": wrap_untrusted_tool_data(tu.name, payload),
                    "is_error": not bool(payload.get("ok")),
                }
            )

        messages.append({"role": "user", "content": tool_results_content})

    yield format_sse(
        "done",
        {
            "mode": "claude",
            "model": model_name,
            "tool_calls": tool_calls,
            "lang": lang,
            "as_of": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        },
    )


def stream_agent_chat(
    db: Session,
    req: AgentChatRequest,
) -> Generator[str, None, None]:
    """Point d'entrée unique du flux SSE (Claude si clé présente, sinon mode gratuit)."""
    settings = get_settings()
    lang = detect_language(req.message, fallback=req.lang)
    has_claude = bool(settings.anthropic_api_key.strip())
    data_mode = "live" if (db.scalar(select(func.count(Match.id)).where(Match.is_demo.is_(False))) or 0) > 0 else "demo"
    selected_model = select_model(req.message, settings) if has_claude else "footvision-router-mvp"
    as_of = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    yield format_sse(
        "meta",
        {
            "mode": "claude" if has_claude else "deterministic",
            "model": selected_model,
            "lang": lang,
            "as_of": as_of,
            "data_mode": data_mode,
        },
    )

    if not has_claude:
        yield from _run_deterministic_mvp(db, req, lang)
        return

    try:
        yield from _run_claude_stream(db, req, settings, lang, selected_model)
    except Exception as exc:
        # Ne jamais exposer la clé ni une trace brute : bascule proprement en mode déterministe
        err_notice = (
            f"Claude API temporarily unavailable ({type(exc).__name__}) — falling back to direct Footvision tools."
            if lang == "en"
            else f"API Claude temporairement indisponible ({type(exc).__name__}) — bascule automatique sur les outils directs Footvision."
        )
        yield format_sse("notice", {"level": "warning", "message": err_notice})
        yield from _run_deterministic_mvp(db, req, lang)
