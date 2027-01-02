"""Every SKILL.md is a valid Agent Skill (agentskills.io: name + description frontmatter, name
matches its folder, lowercase-hyphen, <= 64 chars; description <= 1024) and cites the shared rubric,
and the copies that ship (references/, the integration's bundled_skills/) are in sync."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from custom_components.sunrise.general import GUIDES, OPS, PARTS, General
from custom_components.sunrise.store import frontmatter, validate_skill

ROOT = Path(__file__).resolve().parent.parent
SKILLS = sorted(p for p in (ROOT / "skills").glob("*/SKILL.md"))
# Seven guides an agent is shown, and the parts they send it to.
V0 = {*GUIDES.values(), *PARTS}


def test_seven_guides_and_their_parts_are_all_here() -> None:
    assert {p.parent.name for p in SKILLS} == V0
    assert len(GUIDES) == 7 and not set(GUIDES.values()) & set(PARTS)
    for part, guide in PARTS.items():  # a part is never listed, so its guide has to say it's there, in the line an agent sees
        text = (ROOT / "skills" / guide / "SKILL.md").read_text(encoding="utf-8")
        assert part in frontmatter(text)["description"], part
    assert all(len(frontmatter(p.read_text(encoding="utf-8"))["description"]) <= 300 for p in SKILLS)


@pytest.mark.parametrize("path", SKILLS, ids=lambda p: p.parent.name)
def test_skill_is_valid_and_cites_the_rubric(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert validate_skill(path.parent.name, text) == []
    fm = frontmatter(text)
    assert 40 < len(fm["description"]) <= 1024
    assert "references/RUBRIC.md" in text and "references/HOUSE-BASICS.md" in text
    assert (path.parent / "references" / "RUBRIC.md").is_file()
    assert len(text.splitlines()) <= 160, "keep skills short"


def test_rubric_has_the_owners_checks_and_safety_rules() -> None:
    rubric = (ROOT / "skills" / "_shared" / "RUBRIC.md").read_text(encoding="utf-8")
    for words in ("read", "Plain words", "At most 3", "Never a wrong instruction", "without read-back", "No jargon",
                  "Never change router settings", "backup"):
        assert words in rubric, words
    assert all(f"| R{i} |" in rubric for i in range(1, 7)) and all(f"S{i}:" in rubric for i in range(1, 8))


def test_skills_are_general_and_use_memory_for_the_specifics() -> None:
    """A shipped skill holds the method; one house's brands, models and addresses belong in memory."""
    for path in SKILLS:
        text = path.read_text(encoding="utf-8")
        assert "`notes`" in text or "house.md" in text, path.parent.name
        assert not re.search(r"\b(WiZ|Verizon|Fios|CR1000|Spectrum|Govee|\d+\.\d+\.\d+\.\d+)\b", text), path.parent.name


ONE_HOUSE = re.compile(r"\b(Verizon|Fios|CR1000|Spectrum|Govee|Console Home|console-home|console\.local)\b")
# `console-home` used to be only the first house's repository. Since the owner's decision of 30 December 2026 it is
# the repository everything not on the Marketplace lives in, housekeeper included, and the operator's plugin skills
# point there for preparing a box. That one reference is allowed, and nothing else about it is.
PREPARES_A_BOX = "`tools/housekeeper` in `console-home`"
OPERATORS = ("connect-to-box/skills/connect-to-box", "sunrise/skills/install", "sunrise/skills/update", "sunrise/skills/explain")


def _brand_only_as_a_helper(text: str) -> list[str]:
    """Sentences naming WiZ that don't say it's a helper Sunrise has (not *the* example of a device)."""
    sentences = re.split(r"(?<=[.!?])\s+", " ".join(text.split()))
    return [x for x in sentences if re.search(r"\bWiZ\b", x) and "helper" not in x]


def test_plugin_readme_and_tool_text_are_general() -> None:
    """What every agent and owner reads names no one house's provider, router or box, and names a
    brand only as a kind of device Sunrise has a helper for."""
    from custom_components.sunrise.api import RULES, SPECS  # noqa: PLC0415

    texts = {str(p.relative_to(ROOT)): p.read_text(encoding="utf-8") for p in [ROOT / "README.md", *ROOT.glob("claude-plugins/**/*.md")]}
    texts |= {f"tool {s.name}": f"{s.title}. {s.description}" for s in SPECS} | {"RULES": RULES}
    for name, text in texts.items():
        text = text.replace(PREPARES_A_BOX, "") if name.startswith("claude-plugins/") else text
        assert not ONE_HOUSE.search(text), (name, ONE_HOUSE.search(text).group(0))
        assert not _brand_only_as_a_helper(text), (name, _brand_only_as_a_helper(text))


@pytest.mark.parametrize("skill", OPERATORS)
def test_a_plugin_skill_says_it_is_the_operators_tool(skill: str) -> None:
    """The Claude Code plugins are for whoever prepares or looks after a box, never for the household. Each
    says so in the lines under its title, and the ones that touch a box say where a new one is prepared."""
    text = (ROOT / "claude-plugins" / skill / "SKILL.md").read_text(encoding="utf-8")
    top = text.split("\n# ", 1)[1].split("\n\n", 2)[1]
    assert top.startswith("> **The operator's tool.**"), top[:60]
    assert len(top.splitlines()) <= 3
    assert ("household" in top) and ((PREPARES_A_BOX in top) or skill.endswith("explain"))


# An address on someone's own network or tailnet (the router's usual 192.168.1.1 is fine in an example).
# People's names, makers and device names aren't listed here: this file is public too.
FIRST_HOUSE = re.compile(
    r"\b192\.168\.(?!1\.1\b)\d{1,3}\.\d{1,3}\b(?!/)|\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b",
)


def test_nothing_that_ships_names_the_first_house() -> None:
    """Skills, their shipped copies, the plugins, the README and the integration's own code and tool text
    hold no address on one household's own network: another house installs exactly these files."""
    from custom_components.sunrise.api import RULES, SPECS  # noqa: PLC0415

    code = ROOT / "custom_components" / "sunrise"
    files = [ROOT / "README.md", *ROOT.glob("skills/**/*.md"), *code.rglob("*.md"), *code.rglob("*.py"), *code.rglob("*.json"),
             *(p for p in ROOT.glob("claude-plugins/**/*") if p.is_file()), *ROOT.glob(".claude-plugin/*.json")]
    assert len(files) > 60
    texts = {str(p.relative_to(ROOT)): p.read_text(encoding="utf-8") for p in files}
    texts |= {f"tool {s.name}": f"{s.title}. {s.description}" for s in SPECS} | {"RULES": RULES}
    for name, text in texts.items():
        found = FIRST_HOUSE.search(text)
        assert not found, (name, found.group(0))


def test_the_router_rule_reads_the_same_everywhere() -> None:
    rubric = (ROOT / "skills" / "_shared" / "RUBRIC.md").read_text(encoding="utf-8")
    basics = (ROOT / "skills" / "_shared" / "HOUSE-BASICS.md").read_text(encoding="utf-8")
    from custom_components.sunrise.api import RULES  # noqa: PLC0415

    for text in (rubric, basics, RULES):
        flat = " ".join(text.split())
        assert "yes to each change" in flat or "yes to this one change" in flat
        assert "password" in flat


def test_every_handoff_names_a_skill_that_exists_and_every_skill_says_its_handoffs() -> None:
    """Skills chain by naming each other in one line; a name that isn't a shipped skill is a dead end."""
    from custom_components.sunrise.api import RULES  # noqa: PLC0415

    for path in SKILLS:
        text = path.read_text(encoding="utf-8")
        assert "## Hands off to / called from" in text, path.parent.name
        named = set(re.findall(r"`([a-z]+(?:-[a-z]+)+)`", text))
        assert named <= V0, (path.parent.name, named - V0)
    assert set(re.findall(r"\b([a-z]+(?:-[a-z]+){1,2})\b(?= then| first)", RULES)) <= V0 | set(GUIDES)


def test_house_basics_is_not_a_skill() -> None:
    assert not (ROOT / "skills" / "_shared" / "SKILL.md").exists()


def test_shipped_copies_are_in_sync() -> None:
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "sync_skills.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + "\nrun: python3 scripts/sync_skills.py"


def test_house_basics_says_what_needs_the_internet() -> None:
    assert "Internet" in (ROOT / "skills" / "_shared" / "HOUSE-BASICS.md").read_text(encoding="utf-8")


def test_every_tool_a_skill_names_exists() -> None:
    """The shared basics list exactly the tools the integration serves, and no skill, README or
    plugin text names a tool that was removed."""
    from custom_components.sunrise.api import SPECS

    tools = {"look", "act", "change", "guide", "notes"}
    old = {s.name for s in SPECS} - {"act", "routine", "undo", "update", "backup", "changes", "audit", "usage"}  # words of their own
    basics = (ROOT / "skills" / "_shared" / "HOUSE-BASICS.md").read_text(encoding="utf-8")
    listed = basics.split("Their names are", 1)[1].split("When several", 1)[0]
    assert set(re.findall(r"`([a-z_]+)`", listed)) == tools
    gone = {"profile_get", "profile_update", "skill_history", "skill_revert", "memory_history", "memory_revert"}
    texts = [*ROOT.glob("skills/**/*.md"), ROOT / "README.md", *ROOT.glob("claude-plugins/**/*.md")]
    for path in texts:
        text = path.read_text(encoding="utf-8")
        assert not {g for g in gone if g in text}, path
        assert "`suggestions`" not in text, path
        if "skills" in path.parts and "claude-plugins" not in path.parts:  # an MCP client isn't given these names
            assert not {t for t in old if f"`{t}`" in text or f"`{t} " in text}, path


def test_everything_a_guide_looks_at_or_changes_is_there() -> None:
    have = {op.tool for op in OPS}
    looks, changes = General().names("look", have), General().names("change", have)
    for path in [*SKILLS, ROOT / "skills" / "_shared" / "HOUSE-BASICS.md"]:
        text = path.read_text(encoding="utf-8")
        for about in re.findall(r"`look`\s+about=([a-z_]+)", text):
            assert about in looks, (path.parent.name, about)
        for do in re.findall(r"`change`\s+([a-z_]+\.[a-z_]+|undo|follow)\b", text):
            assert do in changes, (path.parent.name, do)


# The skills that walk a person through something. Each is written for someone who isn't technical.
FOR_THE_PERSON = ("welcome", "add-a-device", "learn-the-house", "improve-home", "music-assistant", "device-diagnosis",
                  "wifi-diagnosis")
# A path into Home Assistant's settings ("Settings → Devices & services", "Settings, System, Backups").
SETTINGS_PATH = re.compile(r"Settings\s*(?:→|->|>|,)\s*[A-Z]")
# Where one is still written, because leaving it out would be untrue: restoring a checkpoint has no other way,
# and custom-cards is for someone who is building (it says so).
PATH_IS_NEEDED = {"undo": 1, "custom-cards": 1}
# A layer's tools the skills may name. They are Console's, and a skill says so each time.
LAYER_TOOLS = ("connect", "screen", "vault", "search")


def _skill(name: str) -> str:
    return (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", FOR_THE_PERSON)
def test_a_skill_for_the_person_says_who_they_are_and_sends_them_nowhere(name: str) -> None:
    text = _skill(name)
    assert re.search(r"(?:isn't|not) technical", text), "says who it is for"
    assert not SETTINGS_PATH.search(text), SETTINGS_PATH.search(text).group(0)
    assert "Devices & services" not in text


def test_a_settings_path_is_written_only_where_it_has_to_be() -> None:
    found = {p.parent.name: len(SETTINGS_PATH.findall(p.read_text(encoding="utf-8"))) for p in SKILLS}
    assert {name: count for name, count in found.items() if count} == PATH_IS_NEEDED
    assert "Who this is for" in _skill("custom-cards") and "never ask for it in the chat" in _skill("undo")
    for shared in ("HOUSE-BASICS.md", "RUBRIC.md"):
        assert not SETTINGS_PATH.search((ROOT / "skills" / "_shared" / shared).read_text(encoding="utf-8")), shared


def test_house_basics_says_who_the_person_is_and_which_screen_to_show() -> None:
    """Every skill reads it: the person, the screens a layer on top can show in the chat, and the plain
    words for an agent that has none of them."""
    basics = (ROOT / "skills" / "_shared" / "HOUSE-BASICS.md").read_text(encoding="utf-8")
    person = basics.split("## The person", 1)[1].split("## Screens", 1)[0]
    for words in ("not technical", "can't debug", "one tap or one sentence", "Nobody is sent anywhere"):
        assert words in person, words
    screens = " ".join(basics.split("## Screens", 1)[1].split("\n## ", 1)[0].split())
    assert "They are Console's, not Sunrise's" in screens and "With no such tool" in screens
    for tool in LAYER_TOOLS:
        assert f"`{tool}`" in screens, tool
    assert "Never describe a button, a menu or a screen you have not seen" in screens
    rubric = (ROOT / "skills" / "_shared" / "RUBRIC.md").read_text(encoding="utf-8")
    assert "one tap or one sentence" in rubric and "Nobody was sent to a settings page" in rubric


def test_a_layers_tool_is_named_as_the_layers_and_with_what_to_do_without_it() -> None:
    """Sunrise serves none of these, so a skill that names one says whose it is: an agent without Console
    must not go looking for it."""
    from custom_components.sunrise.api import SPECS  # noqa: PLC0415

    assert not {s.name for s in SPECS} & set(LAYER_TOOLS)
    for path in SKILLS:
        text = path.read_text(encoding="utf-8")
        assert "web__search" not in text, path
        for tool in LAYER_TOOLS:
            for found in re.finditer(f"`{tool}`", text):  # whose it is, said within the few lines before
                assert "Console" in text[max(0, found.start() - 400) : found.start()], (path.parent.name, tool, found.start())


def test_add_a_device_shows_the_setup_screen_instead_of_naming_a_page() -> None:
    text = _skill("add-a-device")
    for words in ("`connect`", "`change` device.add", "With no such tool", "never ask for one in the chat", "thing.hide"):
        assert words in text, words


def test_improve_home_searches_before_it_reasons_from_memory() -> None:
    text = _skill("improve-home")
    assert "Search before you reason from memory" in text
    assert "A web search tool when there is one (Console's is `search`)" in text
    assert "from memory and may be out of date" in text


def test_music_is_one_sign_in_and_says_what_it_cannot_know() -> None:
    """Music Assistant is already in the house. The skill asks for no address, port or token, and tells the
    agent to read the screens it can't know instead of describing them."""
    text = _skill("music-assistant")
    assert "## Phase 1: the one step, their Spotify" in text
    assert "Don't describe Music Assistant's or Spotify's own screens from memory" in text
    assert "What you don't know, so check instead of asserting" in text
    assert "Providers" not in text and not re.search(r"\b8095\b|mass\.local", text)
    # Each action it names is one Home Assistant's own Music Assistant integration serves.
    for action in re.findall(r"`music_assistant\.([a-z_]+)`", text):
        assert action in {"play_media", "transfer_queue", "search", "get_queue", "get_library", "play_announcement"}, action


def test_welcome_is_one_person_at_a_time_and_can_be_taken_over() -> None:
    text = _skill("welcome")
    assert text.count("Keep going, or stop here?") >= 5  # the rule, three stage exits and the words
    assert "`Onboarding: stage <n> of 4 done, <date>`" in text and "`Onboarding: finished, <date>`" in text
    assert "No name on this line" in text and "`With: <first name>`" in text
    assert "**One person onboards at a time**" in text and "take-over" in text and "never start again" in text
    for stage in ("stage 1, learn the house", "stage 2, bring in what's waiting", "stage 3, one quick win", "stage 4, make it smarter"):
        assert stage in text, stage


def test_diagnosis_switches_a_disabled_thing_back_on_itself() -> None:
    assert "`change` thing.enable" in _skill("device-diagnosis")
    wifi = _skill("wifi-diagnosis")
    assert "the router, only if it comes to that" in wifi and "never assume" in wifi and "A short note" not in wifi.split("## Phase 3", 1)[0]
