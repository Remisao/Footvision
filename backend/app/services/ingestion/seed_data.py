"""Jeu de données de démonstration réaliste (marqué is_demo=True).

Permet de tester l'application complète immédiatement en local sans clé API.
Dès que FOOTBALL_DATA_API_TOKEN est renseigné, lancez jobs/sync_daily.py
pour remplacer/compléter ces données par les matchs réels.
"""

from datetime import datetime, timedelta, timezone
import math
import random
from typing import Dict, List, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.db_models import Competition, Match, OddsSnapshot, Team

# Définition des championnats et équipes avec forces relatives réalistes (attaque, défense)
DEMO_LEAGUES: List[dict] = [
    {
        "code": "PL",
        "name": "Premier League",
        "country": "England",
        "priority": 1,
        "region": "Europe",
        "co_uk": "E0",
        "has_rich": True,
        "referees": ["Michael Oliver", "Anthony Taylor", "Paul Tierney", "Simon Hooper", "Chris Kavanagh"],
        "teams": [
            ("Manchester City", "Man City", 2.25, 0.78, "Etihad Stadium", 53.4831, -2.2004),
            ("Arsenal", "Arsenal", 2.10, 0.76, "Emirates Stadium", 51.5549, -0.1084),
            ("Liverpool", "Liverpool", 2.18, 0.85, "Anfield", 53.4308, -2.9608),
            ("Chelsea", "Chelsea", 1.78, 1.05, "Stamford Bridge", 51.4817, -0.1909),
            ("Tottenham Hotspur", "Tottenham", 1.82, 1.18, "Tottenham Hotspur Stadium", 51.6042, -0.0662),
            ("Newcastle United", "Newcastle", 1.72, 1.02, "St James' Park", 54.9756, -1.6217),
            ("Aston Villa", "Aston Villa", 1.66, 1.10, "Villa Park", 52.5092, -1.8848),
            ("Manchester United", "Man United", 1.54, 1.24, "Old Trafford", 53.4631, -2.2913),
            ("Brighton", "Brighton", 1.52, 1.22, "Amex Stadium", 50.8616, -0.0837),
            ("West Ham United", "West Ham", 1.38, 1.35, "London Stadium", 51.5387, -0.0166),
            ("Brentford", "Brentford", 1.44, 1.32, "Gtech Community Stadium", 51.4907, -0.2886),
            ("Fulham", "Fulham", 1.35, 1.28, "Craven Cottage", 51.4749, -0.2217),
        ],
    },
    {
        "code": "FL1",
        "name": "Ligue 1",
        "country": "France",
        "priority": 2,
        "region": "Europe",
        "co_uk": "F1",
        "has_rich": True,
        "referees": ["Clément Turpin", "François Letexier", "Benoît Bastien", "Jérôme Brisard"],
        "teams": [
            ("Paris Saint-Germain", "PSG", 2.38, 0.78, "Parc des Princes", 48.8414, 2.2530),
            ("AS Monaco", "Monaco", 1.88, 1.06, "Stade Louis II", 43.7276, 7.4157),
            ("Olympique de Marseille", "Marseille", 1.76, 1.08, "Orange Vélodrome", 43.2698, 5.3959),
            ("LOSC Lille", "Lille", 1.62, 0.94, "Stade Pierre-Mauroy", 50.6119, 3.1305),
            ("Olympique Lyonnais", "Lyon", 1.68, 1.20, "Groupama Stadium", 45.7653, 4.9820),
            ("OGC Nice", "Nice", 1.48, 1.00, "Allianz Riviera", 43.7051, 7.1926),
            ("RC Lens", "Lens", 1.46, 1.06, "Stade Bollaert-Delelis", 50.4329, 2.8150),
            ("Stade Rennais", "Rennes", 1.44, 1.24, "Roazhon Park", 48.1075, -1.7128),
            ("Stade Brestois", "Brest", 1.38, 1.18, "Stade Francis-Le Blé", 48.4029, -4.4616),
            ("Toulouse FC", "Toulouse", 1.26, 1.28, "Stadium de Toulouse", 43.5831, 1.4341),
        ],
    },
    {
        "code": "PD",
        "name": "La Liga",
        "country": "Spain",
        "priority": 3,
        "region": "Europe",
        "co_uk": "SP1",
        "has_rich": True,
        "referees": ["Jesús Gil Manzano", "José María Sánchez", "Alejandro Hernández"],
        "teams": [
            ("Real Madrid", "Real Madrid", 2.28, 0.76, "Santiago Bernabéu", 40.4531, -3.6883),
            ("FC Barcelona", "Barcelona", 2.34, 0.84, "Spotify Camp Nou", 41.3809, 2.1228),
            ("Atlético de Madrid", "Atlético", 1.84, 0.82, "Metropolitano", 40.4362, -3.5995),
            ("Athletic Club", "Athletic", 1.56, 0.96, "San Mamés", 43.2641, -2.9494),
            ("Real Sociedad", "Real Sociedad", 1.48, 0.98, "Reale Arena", 43.3014, -1.9736),
            ("Villarreal CF", "Villarreal", 1.66, 1.26, "Estadio de la Cerámica", 39.9442, -0.1036),
            ("Real Betis", "Betis", 1.42, 1.16, "Benito Villamarín", 37.3565, -5.9818),
            ("Sevilla FC", "Sevilla", 1.32, 1.24, "Ramón Sánchez-Pizjuán", 37.3841, -5.9706),
        ],
    },
    {
        "code": "BL1",
        "name": "Bundesliga",
        "country": "Germany",
        "priority": 4,
        "region": "Europe",
        "co_uk": "D1",
        "has_rich": True,
        "referees": ["Felix Zwayer", "Daniel Siebert", "Tobias Stieler"],
        "teams": [
            ("Bayern Munich", "Bayern", 2.52, 0.88, "Allianz Arena", 48.2188, 11.6247),
            ("Bayer Leverkusen", "Leverkusen", 2.18, 0.90, "BayArena", 51.0382, 7.0022),
            ("Borussia Dortmund", "Dortmund", 2.04, 1.14, "Signal Iduna Park", 51.4926, 7.4519),
            ("RB Leipzig", "Leipzig", 1.86, 1.04, "Red Bull Arena", 51.3458, 12.3483),
            ("VfB Stuttgart", "Stuttgart", 1.78, 1.16, "MHP Arena", 48.7923, 9.2321),
            ("Eintracht Frankfurt", "Frankfurt", 1.68, 1.24, "Deutsche Bank Park", 50.0686, 8.6454),
            ("SC Freiburg", "Freiburg", 1.42, 1.26, "Europa-Park Stadion", 48.0211, 7.8297),
            ("Werder Bremen", "Bremen", 1.36, 1.44, "Weserstadion", 53.0664, 8.8376),
        ],
    },
    {
        "code": "SA",
        "name": "Serie A",
        "country": "Italy",
        "priority": 5,
        "region": "Europe",
        "co_uk": "I1",
        "has_rich": True,
        "referees": ["Daniele Orsato", "Marco Guida", "Maurizio Mariani"],
        "teams": [
            ("Inter Milan", "Inter", 2.16, 0.74, "San Siro", 45.4781, 9.1240),
            ("AC Milan", "AC Milan", 1.84, 1.04, "San Siro", 45.4781, 9.1240),
            ("Juventus", "Juventus", 1.72, 0.78, "Allianz Stadium", 45.1096, 7.6413),
            ("SSC Napoli", "Napoli", 1.92, 0.90, "Stadio Diego Armando Maradona", 40.8279, 14.1931),
            ("Atalanta", "Atalanta", 2.02, 1.08, "Gewiss Stadium", 45.7090, 9.6809),
            ("AS Roma", "Roma", 1.56, 1.08, "Stadio Olimpico", 41.9341, 12.4547),
            ("SS Lazio", "Lazio", 1.54, 1.12, "Stadio Olimpico", 41.9341, 12.4547),
            ("ACF Fiorentina", "Fiorentina", 1.50, 1.16, "Stadio Artemio Franchi", 43.7808, 11.2823),
        ],
    },
    {
        # Exemple honnête d'une compétition sans historique corners/cartons/tirs
        "code": "BSA",
        "name": "Brasileirão Série A",
        "country": "Brazil",
        "priority": 6,
        "region": "South America",
        "co_uk": None,
        "has_rich": False,
        "referees": [],
        "teams": [
            ("Palmeiras", "Palmeiras", 1.74, 0.88, "Allianz Parque", -23.5275, -46.6785),
            ("Flamengo", "Flamengo", 1.86, 0.98, "Maracanã", -22.9121, -43.2302),
            ("Botafogo", "Botafogo", 1.66, 0.96, "Nilton Santos", -22.8932, -43.2923),
            ("São Paulo", "São Paulo", 1.48, 1.08, "MorumBIS", -23.6001, -46.7202),
            ("Corinthians", "Corinthians", 1.38, 1.16, "Neo Química Arena", -23.5453, -46.4742),
            ("Grêmio", "Grêmio", 1.42, 1.24, "Arena do Grêmio", -29.9740, -51.1949),
        ],
    },
]


def _poisson_sample(rng: random.Random, lam: float) -> int:
    """Échantillonnage Poisson simple (algorithme de Knuth)."""
    lam = max(0.05, min(lam, 6.0))
    l_val = math.exp(-lam)
    k = 0
    p = 1.0
    while p > l_val:
        k += 1
        p *= rng.random()
    return k - 1


def _synthetic_fair_1x2(lam_h: float, lam_a: float) -> Tuple[float, float, float]:
    """Calcule des cotes d'ouverture approximatives pour le jeu de démo."""
    max_g = 7
    p_h = p_d = p_a = 0.0
    for hg in range(max_g):
        ph = math.exp(-lam_h) * (lam_h**hg) / math.factorial(hg)
        for ag in range(max_g):
            pa = math.exp(-lam_a) * (lam_a**ag) / math.factorial(ag)
            p = ph * pa
            if hg > ag:
                p_h += p
            elif hg == ag:
                p_d += p
            else:
                p_a += p
    margin = 1.05
    return (
        round(max(1.06, 1.0 / max(p_h * margin, 0.02)), 2),
        round(max(1.06, 1.0 / max(p_d * margin, 0.02)), 2),
        round(max(1.06, 1.0 / max(p_a * margin, 0.02)), 2),
    )


def seed_demo_database(db: Session, force: bool = False) -> Dict[str, int]:
    """Remplit la base avec un historique multi-saisons + 5+ matchs à venir par équipe."""
    existing_matches = db.scalar(select(func.count(Match.id))) or 0
    if existing_matches > 0 and not force:
        return {"skipped": 1, "matches_created": 0, "teams_created": 0}

    rng = random.Random(20261229)
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    weather_options = [
        ("Clear sky", 14.0, 0.0, 11.0),
        ("Partly cloudy", 11.5, 0.0, 16.0),
        ("Light rain", 9.0, 1.8, 22.0),
        ("Overcast", 10.0, 0.4, 15.0),
        ("Moderate rain", 7.5, 4.2, 26.0),
    ]

    teams_created = 0
    matches_created = 0

    for league in DEMO_LEAGUES:
        comp = db.scalar(select(Competition).where(Competition.code == league["code"]))
        if comp is None:
            comp = Competition(
                code=league["code"],
                name=league["name"],
                country=league["country"],
                priority=league["priority"],
                region=league["region"],
                has_halftime=True,
                has_corners=league["has_rich"],
                has_cards=league["has_rich"],
                has_shots=league["has_rich"],
                has_odds=True,
                has_referee=bool(league["referees"]),
                football_data_co_uk_code=league["co_uk"],
            )
            db.add(comp)
            db.flush()

        team_objs: List[Tuple[Team, float, float]] = []
        for full_name, short_name, atk, dfn, stadium, lat, lon in league["teams"]:
            ext_id = f"demo:{league['code']}:{short_name.lower().replace(' ', '_')}"
            team = db.scalar(select(Team).where(Team.external_id == ext_id))
            if team is None:
                team = Team(
                    external_id=ext_id,
                    name=full_name,
                    short_name=short_name,
                    country=league["country"],
                    stadium_name=stadium,
                    stadium_lat=lat,
                    stadium_lon=lon,
                    elo_rating=round(1450 + (atk - dfn) * 210, 1),
                    is_demo=True,
                )
                db.add(team)
                db.flush()
                teams_created += 1
            team_objs.append((team, atk, dfn))

        n = len(team_objs)
        # Génère 2 saisons historiques (environ 2x aller-retour) terminées avant hier
        for season_idx, season_label in enumerate(["2024", "2025"]):
            season_start = now - timedelta(days=520 - season_idx * 250)
            fixtures: List[Tuple[int, int]] = []
            for i in range(n):
                for j in range(n):
                    if i != j:
                        fixtures.append((i, j))
            rng.shuffle(fixtures)

            total_fx = len(fixtures)
            for idx, (hi, ai) in enumerate(fixtures):
                day_offset = int((idx / max(total_fx, 1)) * 225)
                kickoff = season_start + timedelta(days=day_offset, hours=rng.choice([14, 16, 19, 20]))
                if kickoff >= now - timedelta(days=1):
                    continue

                h_team, h_atk, h_def = team_objs[hi]
                a_team, a_atk, a_def = team_objs[ai]
                # Légère dérive de forme sur les saisons
                form_drift = 1.0 + (season_idx * 0.03)
                lam_h = max(0.35, h_atk * a_def * 1.16 * form_drift)
                lam_a = max(0.25, a_atk * h_def * 0.88)

                hg = _poisson_sample(rng, lam_h)
                ag = _poisson_sample(rng, lam_a)
                h_ht = sum(1 for _ in range(hg) if rng.random() < 0.44)
                a_ht = sum(1 for _ in range(ag) if rng.random() < 0.44)
                w_sum, w_temp, w_prec, w_wind = rng.choice(weather_options)
                ref = rng.choice(league["referees"]) if league["referees"] else None

                match = Match(
                    external_id=f"demo:{league['code']}:{season_label}:{idx}",
                    competition_id=comp.id,
                    season=season_label,
                    matchday=(idx // max(n // 2, 1)) + 1,
                    kickoff_at=kickoff,
                    status="FINISHED",
                    home_team_id=h_team.id,
                    away_team_id=a_team.id,
                    home_goals=hg,
                    away_goals=ag,
                    home_ht_goals=h_ht,
                    away_ht_goals=a_ht,
                    home_shots=max(3, hg * 2 + _poisson_sample(rng, 7.5 + h_atk * 2.2)) if league["has_rich"] else None,
                    away_shots=max(2, ag * 2 + _poisson_sample(rng, 6.0 + a_atk * 1.8)) if league["has_rich"] else None,
                    home_shots_on_target=(
                        max(hg, _poisson_sample(rng, 2.8 + h_atk * 1.5)) if league["has_rich"] else None
                    ),
                    away_shots_on_target=(
                        max(ag, _poisson_sample(rng, 2.1 + a_atk * 1.2)) if league["has_rich"] else None
                    ),
                    home_corners=_poisson_sample(rng, 4.0 + h_atk * 1.1) if league["has_rich"] else None,
                    away_corners=_poisson_sample(rng, 3.2 + a_atk * 0.9) if league["has_rich"] else None,
                    home_yellow_cards=_poisson_sample(rng, 1.7 + (0.4 if w_prec > 1 else 0.0)) if league["has_rich"] else None,
                    away_yellow_cards=_poisson_sample(rng, 2.0 + (0.4 if w_prec > 1 else 0.0)) if league["has_rich"] else None,
                    home_red_cards=1 if (league["has_rich"] and rng.random() < 0.05) else (0 if league["has_rich"] else None),
                    away_red_cards=1 if (league["has_rich"] and rng.random() < 0.07) else (0 if league["has_rich"] else None),
                    referee_name=ref,
                    venue=h_team.stadium_name,
                    weather_summary=w_sum,
                    weather_temp_c=w_temp,
                    weather_precip_mm=w_prec,
                    weather_wind_kmh=w_wind,
                    source="seed_demo",
                    is_demo=True,
                )
                db.add(match)
                db.flush()
                matches_created += 1

                oh, od, oa = _synthetic_fair_1x2(lam_h, lam_a)
                for sel, odd in (("H", oh), ("D", od), ("A", oa)):
                    db.add(
                        OddsSnapshot(
                            match_id=match.id,
                            bookmaker="demo_open",
                            market="1x2",
                            selection=sel,
                            odds_value=odd,
                            captured_at=kickoff - timedelta(hours=36),
                            source="seed_demo",
                        )
                    )
                    # Légère dérive simulée pour montrer l'indicateur mouvement de cotes
                    drift = rng.uniform(-0.08, 0.08)
                    db.add(
                        OddsSnapshot(
                            match_id=match.id,
                            bookmaker="demo_close",
                            market="1x2",
                            selection=sel,
                            odds_value=round(max(1.05, odd + drift), 2),
                            captured_at=kickoff - timedelta(hours=1),
                            source="seed_demo",
                        )
                    )

        # Génère un calendrier à venir garantissant >= 5 prochains matchs par équipe
        # avec une journée complète AUJOURD'HUI pour le Pari du jour
        upcoming_pairs: List[Tuple[int, int]] = []
        # 7 tours circulaires pour garantir >= 5 prochains matchs même si le serveur tourne plusieurs jours
        indices = list(range(n))
        for rnd in range(7):
            rotated = [indices[0]] + indices[1:]
            half = n // 2
            for k in range(half):
                a_idx = rotated[k]
                b_idx = rotated[n - 1 - k]
                if (rnd + k) % 2 == 0:
                    upcoming_pairs.append((a_idx, b_idx))
                else:
                    upcoming_pairs.append((b_idx, a_idx))
            indices = [indices[0]] + [indices[-1]] + indices[1:-1]

        half = n // 2
        for idx, (hi, ai) in enumerate(upcoming_pairs):
            round_num = idx // half
            slot_in_round = idx % half
            # round 0 -> aujourd'hui (pour que "Pari du jour" soit immédiatement testable)
            if round_num == 0:
                kickoff = now.replace(hour=23, minute=min(55, 10 + (slot_in_round * 7) % 45))
                if kickoff <= datetime.now(timezone.utc):
                    kickoff = now.replace(hour=23, minute=59)
            else:
                day_offset = round_num * 3 + (slot_in_round % 2)
                hour = rng.choice([15, 17, 19, 20])
                kickoff = (now + timedelta(days=day_offset)).replace(hour=hour, minute=0)
            h_team, h_atk, h_def = team_objs[hi]
            a_team, a_atk, a_def = team_objs[ai]
            lam_h = max(0.35, h_atk * a_def * 1.16)
            lam_a = max(0.25, a_atk * h_def * 0.88)
            w_sum, w_temp, w_prec, w_wind = rng.choice(weather_options)
            ref = rng.choice(league["referees"]) if league["referees"] else None

            match = Match(
                external_id=f"demo:{league['code']}:upcoming:{idx}",
                competition_id=comp.id,
                season="2026",
                matchday=20 + round_num,
                kickoff_at=kickoff,
                status="SCHEDULED",
                home_team_id=h_team.id,
                away_team_id=a_team.id,
                referee_name=ref,
                venue=h_team.stadium_name,
                weather_summary=w_sum,
                weather_temp_c=w_temp,
                weather_precip_mm=w_prec,
                weather_wind_kmh=w_wind,
                source="seed_demo",
                is_demo=True,
            )
            db.add(match)
            db.flush()
            matches_created += 1

            oh, od, oa = _synthetic_fair_1x2(lam_h, lam_a)
            for sel, odd in (("H", oh), ("D", od), ("A", oa)):
                db.add(
                    OddsSnapshot(
                        match_id=match.id,
                        bookmaker="demo_open",
                        market="1x2",
                        selection=sel,
                        odds_value=odd,
                        captured_at=now - timedelta(hours=24),
                        source="seed_demo",
                    )
                )
                drift = rng.uniform(-0.07, 0.05)
                db.add(
                    OddsSnapshot(
                        match_id=match.id,
                        bookmaker="demo_latest",
                        market="1x2",
                        selection=sel,
                        odds_value=round(max(1.05, odd + drift), 2),
                        captured_at=now - timedelta(hours=1),
                        source="seed_demo",
                    )
                )

    db.commit()
    return {"skipped": 0, "teams_created": teams_created, "matches_created": matches_created}
