"""Schémas Pydantic, définitions JSON strictes des outils MVP et formatage SSE."""

import json
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

# Outils exposés à l'étape 2 (MVP strict : 3 outils réutilisant le code existant)
MVP_TOOL_NAMES = ["get_fixtures", "get_team_form", "predict_match"]

MVP_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "get_fixtures",
        "description": (
            "Retourne le calendrier réel des matchs groupés par pays et championnat à partir "
            "de la base de données Footvision (source : football-data.org + flux gratuits). "
            "Utilise cet outil pour les matchs du jour, de demain ou des 4 prochaines semaines."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "days": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 28,
                    "description": "Nombre de jours à couvrir (1 = jour J, 7 = semaine, 28 = 4 semaines).",
                },
                "date": {
                    "type": "string",
                    "description": "Date de départ UTC au format YYYY-MM-DD (optionnel, défaut : aujourd'hui UTC).",
                },
                "team_or_league": {
                    "type": "string",
                    "description": "Filtre optionnel par nom d'équipe, pays ou championnat (ex: 'Arsenal', 'Premier League', 'France').",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_team_form",
        "description": (
            "Recherche une équipe (tous pays) et retourne son profil statistique réel : "
            "rating Elo, forme des 5 et 10 derniers matchs, moyennes de buts domicile/extérieur, "
            "5 derniers résultats et jusqu'à 5 prochains matchs."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "team_name": {
                    "type": "string",
                    "minLength": 2,
                    "maxLength": 80,
                    "description": "Nom ou abréviation du club (ex: 'Arsenal', 'PSG', 'Real Madrid', 'ASEC Mimosas').",
                },
                "upcoming_limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5,
                    "description": "Nombre maximum de prochains matchs à retourner (défaut : 5).",
                },
            },
            "required": ["team_name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "predict_match",
        "description": (
            "Calcule et retourne l'analyse officielle du modèle Footvision (Dixon-Coles + Elo + LightGBM calibré) "
            "pour un match précis : probabilités 1/N/2, double chance, Plus/Moins de buts, BTTS, "
            "top 5 scénarios de score, meilleure option, xG attendus, contexte et données manquantes. "
            "Ne jamais inventer un match ou un chiffre hors de cet outil."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "match_id": {
                    "type": "integer",
                    "description": "Identifiant interne exact du match (recommandé s'il est connu).",
                },
                "home_team": {
                    "type": "string",
                    "description": "Nom de l'équipe à domicile ou première équipe recherchée (si match_id absent).",
                },
                "away_team": {
                    "type": "string",
                    "description": "Nom de l'équipe à l'extérieur ou adversaire recherché (optionnel).",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    },
]


class ChatHistoryMessage(BaseModel):
    """Message précédent transmis pour garder un fil court (sans persistance DB à l'étape 2)."""

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2500)


class AgentChatRequest(BaseModel):
    """Corps validé de POST /api/v1/agent/chat."""

    message: str = Field(min_length=1, max_length=1000)
    lang: Literal["fr", "en"] = "fr"
    history: List[ChatHistoryMessage] = Field(default_factory=list, max_length=12)
    favorite_team: Optional[str] = Field(default=None, max_length=80)


class AgentStatusResponse(BaseModel):
    """État public de l'assistant (aucune clé secrète exposée)."""

    enabled: bool
    mode: Literal["claude", "deterministic"]
    light_model: str
    strong_model: str
    tools: List[str]
    max_tool_calls: int
    rate_limit_per_min: int
    odds_api_configured: bool
    disclaimer_fr: str
    disclaimer_en: str


def format_sse(event: str, payload: Dict[str, Any]) -> str:
    """Formate un événement Server-Sent Events (SSE) valide UTF-8."""
    data = json.dumps(payload, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {data}\n\n"
