"""NBA team labels for the Beyond Odds presentation layer."""

import re

# Canonical abbreviations, common analyst-facing labels and source aliases.
TEAMS = {
    "ATL": ("老鹰", "Atlanta Hawks", "Hawks"),
    "BKN": ("篮网", "Brooklyn Nets", "Nets", "BRK", "BKN", "New Jersey Nets", "NJN"),
    "BOS": ("凯尔特人", "Boston Celtics", "Celtics"),
    "CHA": ("黄蜂", "Charlotte Hornets", "Hornets", "CHO"),
    "CHI": ("公牛", "Chicago Bulls", "Bulls"),
    "CLE": ("骑士", "Cleveland Cavaliers", "Cavaliers", "Cavs"),
    "DAL": ("独行侠", "Dallas Mavericks", "Mavericks", "Mavs"),
    "DEN": ("掘金", "Denver Nuggets", "Nuggets"),
    "DET": ("活塞", "Detroit Pistons", "Pistons"),
    "GSW": ("勇士", "Golden State Warriors", "Warriors", "GS"),
    "HOU": ("火箭", "Houston Rockets", "Rockets"),
    "IND": ("步行者", "Indiana Pacers", "Pacers"),
    "LAC": ("快船", "LA Clippers", "Los Angeles Clippers", "Clippers"),
    "LAL": ("湖人", "Los Angeles Lakers", "LA Lakers", "Lakers"),
    "MEM": ("灰熊", "Memphis Grizzlies", "Grizzlies"),
    "MIA": ("热火", "Miami Heat", "Heat"),
    "MIL": ("雄鹿", "Milwaukee Bucks", "Bucks"),
    "MIN": ("森林狼", "Minnesota Timberwolves", "Timberwolves", "Wolves"),
    "NOP": ("鹈鹕", "New Orleans Pelicans", "Pelicans", "NO", "NOH"),
    "NYK": ("尼克斯", "New York Knicks", "Knicks", "NY"),
    "OKC": ("雷霆", "Oklahoma City Thunder", "Thunder"),
    "ORL": ("魔术", "Orlando Magic", "Magic"),
    "PHI": ("76人", "Philadelphia 76ers", "76ers", "Sixers"),
    "PHX": ("太阳", "Phoenix Suns", "Suns", "PHO"),
    "POR": ("开拓者", "Portland Trail Blazers", "Trail Blazers", "Trailblazers", "Blazers"),
    "SAC": ("国王", "Sacramento Kings", "Kings"),
    "SAS": ("马刺", "San Antonio Spurs", "Spurs", "SA"),
    "TOR": ("猛龙", "Toronto Raptors", "Raptors"),
    "UTA": ("爵士", "Utah Jazz", "Jazz", "UTAH", "UT"),
    "WAS": ("奇才", "Washington Wizards", "Wizards", "WSH", "WSN"),
}
ALIASES = {
    alias.casefold(): labels[0]
    for abbreviation, labels in TEAMS.items()
    for alias in (abbreviation, *labels[1:])
}
MATCH = re.compile(r"\s+(?:vs\.?|v\.?|@|at)\s+", re.IGNORECASE)
EVENT_SLUG = re.compile(r"nba-([a-z]{2,4})-([a-z]{2,4})-(\d{4}-\d{2}-\d{2})(?:-.+)?", re.I)
GAME_SIDE = re.compile(r"^(?P<team>.*?)(?P<suffix>\s*(?:[(:?–—].*)?)$", re.DOTALL)
# ESPN prose can contain player names, so restrict this pass to explicit full team names.
FULL_NAMES = {
    name: label for label, *names in TEAMS.values()
    for name in names if len(name.split()) > 1 and name != "Trail Blazers"
}
TEAM_PROSE = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, FULL_NAMES)) + r")(?!\w)")


def team_name(value):
    if isinstance(value, str):
        return ALIASES.get(" ".join(value.split()).casefold(), value)
    return value


def matchup(away, home):
    return f"{team_name(away)} vs {team_name(home)}"


def matchup_title(value):
    if not isinstance(value, str):
        return value
    sides = MATCH.split(value, maxsplit=1)
    if len(sides) != 2:
        return team_name(value)
    left, right = [GAME_SIDE.fullmatch(side) for side in sides]
    return f"{team_name(left['team'])}{left['suffix']} vs {team_name(right['team'])}{right['suffix']}"


def event_label(slug):
    parts = EVENT_SLUG.fullmatch(slug) if isinstance(slug, str) else None
    if parts:
        away, home, date = parts.groups()
        if away.casefold() in ALIASES and home.casefold() in ALIASES:
            return f"{matchup(away, home)} · {date}"
    return slug


def team_prose(value):
    if isinstance(value, str):
        return TEAM_PROSE.sub(lambda match: FULL_NAMES[match[0]], value)
    return value


def display_teams(frame, *columns):
    return frame.assign(**{column: frame[column].map(team_name) for column in columns if column in frame})


def decision_evidence(evidence):
    result = dict(evidence)
    for key in ("T−6真实双边盘口", "T−24真实双边盘口"):
        if key in result:
            result[key] = [{**book, "team": team_name(book["team"])}
                           if "team" in book else book for book in result[key]]
    if "Elo" in result:
        result["Elo"] = dict(result["Elo"])
        for key in ("已知场次", "评级"):
            if key in result["Elo"]:
                result["Elo"][key] = {team_name(team): value for team, value in result["Elo"][key].items()}
    return result


def espn_team_fields(value, in_team=False):
    """Localize team names in saved ESPN injury displays while retaining source IDs."""
    if isinstance(value, list):
        return [espn_team_fields(item, in_team) for item in value]
    if not isinstance(value, dict):
        return team_name(value) if in_team else value
    team_fields = {"abbreviation", "displayName", "shortDisplayName", "name", "nickname"}
    return {
        key: team_name(item) if in_team and key in team_fields else espn_team_fields(item, key == "team")
        for key, item in value.items()
    }
