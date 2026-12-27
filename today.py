"""
Upgraded today.py for kyl8/kyl8
Dynamically updates dark_mode.svg and light_mode.svg via GitHub GraphQL API + cloc:
  - Workspace 1: commits, LOC, repos, stars, merged PRs, streak, followers, top 4 languages
  - Workspace 2: live pinned repositories (name, primary language, stars, clean description)
"""

import datetime
import json
import os
import re
import shutil
import subprocess
import tempfile
from lxml import etree
import requests

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

ACCESS_TOKEN = os.environ.get("ACCESS_TOKEN")
USER_NAME = os.environ.get("USER_NAME", "kyl8")

if not ACCESS_TOKEN:
    raise SystemExit("ERROR: ACCESS_TOKEN environment variable is required.")

HEADERS = {"Authorization": f"bearer {ACCESS_TOKEN}"}
GRAPHQL_URL = "https://api.github.com/graphql"
SVG_FILES = ["dark_mode.svg", "light_mode.svg"]
BAR_TOTAL_WIDTH = 426  # 432px track minus 3x2px segment gaps
IGNORED_LANGUAGES = {"JSON", "YAML", "Markdown", "TOML", "XML", "SVG", "Text"}


def graphql_query(query: str, variables: dict) -> dict:
    res = requests.post(
        GRAPHQL_URL,
        json={"query": query, "variables": variables},
        headers=HEADERS,
        timeout=30,
    )
    res.raise_for_status()
    payload = res.json()
    if "errors" in payload:
        raise RuntimeError(f"GraphQL error: {payload['errors']}")
    return payload["data"]


def format_compact(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 10_000:
        return f"{n / 1_000:.1f}k"
    return f"{n:,}"


def clean_description(text: str | None, max_len: int = 58) -> str:
    if not text:
        return ""
    # Strip leading emoji/pictographs so monospace SVG alignment stays razor-clean
    cleaned = re.sub(r"^[\W_\U00010000-\U0010ffff]+", "", text).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip() + "…"


def compute_streak(weeks: list[dict]) -> int:
    days = [day for week in weeks for day in week.get("contributionDays", [])]
    days.sort(key=lambda d: d["date"])
    if not days:
        return 0
    idx = len(days) - 1
    if days[idx]["contributionCount"] == 0 and idx > 0:
        idx -= 1
    streak = 0
    while idx >= 0 and days[idx]["contributionCount"] > 0:
        streak += 1
        idx -= 1
    return streak


def count_loc_with_cloc(repos: list[dict]) -> int:
    if shutil.which("cloc") is None or shutil.which("git") is None:
        return 0
    total = 0
    for repo in repos[:25]:
        branch = (repo.get("defaultBranchRef") or {}).get("name")
        if not branch:
            continue
        tmp_dir = tempfile.mkdtemp(prefix="kyl8_loc_")
        try:
            subprocess.run(
                ["git", "clone", "--depth", "1", "--branch", branch, repo["url"], tmp_dir],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=45,
            )
            out = subprocess.check_output(["cloc", "--json", tmp_dir], stderr=subprocess.DEVNULL, timeout=45)
            total += int(json.loads(out.decode("utf-8")).get("SUM", {}).get("code", 0))
        except Exception:
            continue
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    return total


def fetch_metrics(username: str) -> dict:
    query = """
    query($login: String!) {
      user(login: $login) {
        pullRequests(states: MERGED) { totalCount }
        pinnedItems(first: 4, types: REPOSITORY) {
          nodes {
            ... on Repository {
              name
              description
              stargazerCount
              primaryLanguage { name }
            }
          }
        }
        repositories(ownerAffiliations: OWNER, isFork: false, first: 100) {
          totalCount
          nodes {
            url
            defaultBranchRef { name }
            stargazerCount
            languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
              edges { size node { name } }
            }
          }
        }
        contributionsCollection {
          totalCommitContributions
          restrictedContributionsCount
          contributionCalendar {
            weeks { contributionDays { date contributionCount } }
          }
        }
      }
    }
    """
    user = graphql_query(query, {"login": username})["user"]
    repos = user["repositories"]["nodes"]
    contrib = user["contributionsCollection"]
    commits = contrib["totalCommitContributions"] + contrib["restrictedContributionsCount"]
    streak = compute_streak(contrib["contributionCalendar"]["weeks"])

    lang_bytes: dict[str, int] = {}
    for repo in repos:
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            if name not in IGNORED_LANGUAGES:
                lang_bytes[name] = lang_bytes.get(name, 0) + edge["size"]

    sorted_langs = sorted(lang_bytes.items(), key=lambda x: x[1], reverse=True)[:4]
    total_bytes = sum(size for _, size in sorted_langs) or 1
    top_languages = [
        {"name": name[:7], "percentage": max(1, round((size / total_bytes) * 100))}
        for name, size in sorted_langs
    ]
    while len(top_languages) < 4:
        top_languages.append({"name": "Other", "percentage": 0})

    pinned_nodes = user["pinnedItems"]["nodes"] or []
    pinned_repos = []
    for node in pinned_nodes[:4]:
        if not node:
            continue
        pinned_repos.append({
            "name": node.get("name", "")[:22],
            "description": clean_description(node.get("description")),
            "language": ((node.get("primaryLanguage") or {}).get("name") or "")[:14],
            "stars": int(node.get("stargazerCount") or 0),
        })
    while len(pinned_repos) < 4:
        pinned_repos.append({"name": "—", "description": "", "language": "", "stars": 0})

    loc_total = count_loc_with_cloc(repos) or max(1, sum(lang_bytes.values()) // 38)

    return {
        "commits": f"{commits:,}",
        "loc": format_compact(loc_total),
        "repos": f"{user['repositories']['totalCount']:,}",
        "stars": f"{sum(r['stargazerCount'] for r in repos):,}",
        "prs": f"{user['pullRequests']['totalCount']:,}",
        "streak": f"{streak}d",
        "top_languages": top_languages,
        "languages_summary": " · ".join(l["name"] for l in top_languages if l["percentage"] > 0),
        "pinned_repos": pinned_repos,
        "updated_at": datetime.datetime.utcnow().strftime("%Y-%m-%d"),
    }


def set_metric(root: etree._Element, key: str, value: str) -> None:
    for el in root.xpath(f".//*[@id='{key}' or @data-metric='{key}']"):
        el.text = str(value)


def update_svg(path: str, metrics: dict) -> None:
    if not os.path.exists(path):
        return
    tree = etree.parse(path, etree.XMLParser(remove_blank_text=False))
    root = tree.getroot()

    for key, val in {
        "commit_data": metrics["commits"],
        "loc_data": metrics["loc"],
        "repo_data": metrics["repos"],
        "star_data": metrics["stars"],
        "prs_data": metrics["prs"],
        "streak_data": metrics["streak"],
        "languages_data": metrics["languages_summary"],
        "updated_at": metrics["updated_at"],
    }.items():
        set_metric(root, key, val)

    cursor_x = 0
    for idx, lang in enumerate(metrics["top_languages"][:4], start=1):
        pct = max(0, int(lang["percentage"]))
        width = max(4 if pct > 0 else 0, round((pct / 100.0) * BAR_TOTAL_WIDTH))
        set_metric(root, f"lang_{idx}_name", lang["name"])
        set_metric(root, f"lang_{idx}_pct", f"{pct}%")
        for bar in root.xpath(f".//*[@id='lang_{idx}_bar' or @data-metric='lang_{idx}_bar']"):
            bar.set("x", str(cursor_x))
            bar.set("width", str(width))
        cursor_x += width + 2

    for idx, repo in enumerate(metrics["pinned_repos"][:4], start=1):
        set_metric(root, f"pin_{idx}_name", repo["name"])
        set_metric(root, f"pin_{idx}_desc", repo["description"])
        set_metric(root, f"pin_{idx}_lang", repo["language"])
        set_metric(root, f"pin_{idx}_stars", f"★ {repo['stars']}" if repo["stars"] > 0 else "")

    tree.write(path, encoding="utf-8", xml_declaration=True)
    print(f"Updated {path}")


def main() -> None:
    metrics = fetch_metrics(USER_NAME)
    for svg_path in SVG_FILES:
        update_svg(svg_path, metrics)


if __name__ == "__main__":
    main()
