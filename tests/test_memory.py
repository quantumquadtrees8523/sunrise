"""Memory: Markdown files the agent writes and the owner can read, one git commit per change, guarded,
listed in the prompt and shown as sensor.sunrise_memory."""

from __future__ import annotations

from pathlib import Path

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm

from custom_components.sunrise.const import LLM_API_ID
from custom_components.sunrise.store import MEMORY_MAX_BYTES, MemoryError_, SecretRefused, Store, secret_in

from .conftest import call, setup_integration


def test_write_read_list_history_revert_and_delete(tmp_path: Path) -> None:
    s = Store(tmp_path)
    first = s.memory_write("house.md", "# House\n2026-01-02: two floors, router in the hall.", reason="first look")
    assert first["changed"] and first["commit"]
    assert (tmp_path / "memory" / "house.md").read_text().endswith("hall.\n")  # a plain file the owner can open
    s.memory_write("playbooks/router.md", "# Router\nAdmin page is at the gateway address.", reason="learned today")
    assert s.memory_write("house.md", "# House\n2026-01-02: two floors, router in the hall.", reason="same")["changed"] is False
    second = s.memory_write("house.md", "# House\n2026-01-03: three floors.", author="user", reason="they corrected me")
    assert second["commit"] != first["commit"] and "-2026-01-02" in second["diff"]
    listed = {f["name"]: f for f in s.memory_list()}
    assert set(listed) == {"house.md", "playbooks/router.md"} and listed["house.md"]["first_line"] == "House"
    assert [(c["author"], c["reason"]) for c in s.behavior_log("house.md")] == [("user", "they corrected me"), ("agent", "first look")]
    assert len(s.behavior_log()) == 3 and len(s.behavior_log(limit=1)) == 1
    s.behavior_revert(second["commit"])
    assert "two floors" in s.memory_read("house.md")
    gone = s.memory_delete("house.md", reason="wrong house")
    assert gone["deleted"] and s.memory_read("house.md") is None and gone["undo"] == f"behavior_revert commit={gone['commit']}"
    assert s.behavior_log("memory/house.md")[0]["files"] == ["D memory/house.md"]
    s.behavior_revert(gone["commit"])
    assert "two floors" in s.memory_read("house.md")  # a delete can be undone


@pytest.mark.parametrize("name", ["../skills/x.md", "/etc/passwd", "notes.txt", "House.md", "a/b/c/d.md", "", ".hidden.md", "a/../b.md"])
def test_names_stay_inside_the_memory_folder(tmp_path: Path, name: str) -> None:
    with pytest.raises(MemoryError_):
        Store(tmp_path).memory_write(name, "x", reason="r")
    assert not list(tmp_path.rglob("*.md")) and not list(tmp_path.rglob("*.txt"))
    assert not (tmp_path / ".git").exists()  # a refused write makes nothing


@pytest.mark.parametrize("text", [
    "The Wi-Fi password is hunter2abc", "token: abcd1234efgh", "api_key=sk-test-0000000000000000000000",
    "-----BEGIN OPENSSH PRIVATE KEY-----\nabc", "Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345",
    "ha token eyJhbGciOiJIUzI1NiIsInR5cCI6.eyJpc3MiOiJhYmMiLCJpYXQiOjE3.SflKxwRJSMeKKF2QT4fwpM"])
def test_secrets_are_refused(tmp_path: Path, text: str) -> None:
    s = Store(tmp_path)
    with pytest.raises(MemoryError_, match="secret"):
        s.memory_write("house.md", f"# House\n{text}\n", reason="r")
    assert s.memory_list() == []


def test_a_refused_secret_says_what_kind_where_and_what_to_do_and_never_repeats_it(tmp_path: Path) -> None:
    s = Store(tmp_path)
    note = "# House\n2026-01-02: two floors.\nThe Wi-Fi password is hunter2abc\n"
    with pytest.raises(SecretRefused) as alone:
        s.memory_write("house.md", note, reason="r")
    said = str(alone.value)
    assert said.startswith("Not saved: line 3 looks like a secret (a password).") and "hunter2abc" not in said
    assert "stays with the person" in said and "vault" not in said  # nothing here keeps keys: it says what to do instead
    s.vault = True  # the house has a place for keys
    with pytest.raises(SecretRefused) as kept:
        s.memory_write("house.md", note, reason="r")
    said = str(kept.value)
    assert "its vault (Keys, in Console's settings)" in said and "hunter2abc" not in said and "stays with" not in said
    assert "`" not in said and "op=" not in said  # Console shows these words to a person: no tool names
    for text, kind in [("token: abcd1234efgh", "a token"), ("x\n-----BEGIN OPENSSH PRIVATE KEY-----", "a private key"),
                       ("pin: 12345", "a PIN"), ("psk: abcdefgh", "a Wi-Fi password"), ("api_key=sk-test-0000000000000000000000", "a key")]:
        assert secret_in(text)[0] == kind, text
    assert s.memory_list() == []


def test_plain_talk_about_passwords_is_fine_and_size_and_reason_are_checked(tmp_path: Path) -> None:
    s = Store(tmp_path)
    assert s.memory_write("owner.md", "# Owner\nThe router password is on the sticker; they type it themselves.", reason="how they sign in")["changed"]
    with pytest.raises(MemoryError_, match="too long"):
        s.memory_write("log.md", "x" * (MEMORY_MAX_BYTES + 1), reason="r")
    with pytest.raises(MemoryError_, match="why"):
        s.memory_write("log.md", "x", reason=" ")
    with pytest.raises(MemoryError_, match="empty"):
        s.memory_write("log.md", "  ", reason="r")


async def test_tools_prompt_and_sensor(hass: HomeAssistant, hass_admin_user, hass_read_only_user) -> None:
    await setup_integration(hass)
    assert hass.states.get("sensor.sunrise_memory").state == "0"
    saved = await call(hass, "memory_write", {"name": "owner.md", "text": "# Owner\n2026-01-02: wants one recommendation, not a menu.",
                                              "reason": "they said so"}, hass_admin_user.id)
    assert saved.data["changed"] and saved.data["commit"]
    await hass.async_block_till_done()
    state = hass.states.get("sensor.sunrise_memory")
    assert state.state == "1" and state.attributes["files"][0]["name"] == "owner.md"
    assert state.attributes["files"][0]["first_line"] == "Owner" and state.attributes["folder"].endswith("sunrise/memory")
    assert state.attributes["last_change_why"] == "they said so" and state.attributes["last_change_by"] == "agent" and state.attributes["last_change"]
    assert "one recommendation" in (await call(hass, "memory_read", {"name": "owner.md"})).data["text"]
    assert [f["name"] for f in (await call(hass, "memory_list")).data["files"]] == ["owner.md"]
    refused = await call(hass, "memory_write", {"name": "owner.md", "text": "password: hunter2abc", "reason": "r"}, hass_admin_user.id)
    assert refused.data["ok"] is False and "secret" in refused.data["error"]
    outside = await call(hass, "memory_read", {"name": "../skills.json"})
    assert outside.data["ok"] is False
    reader = await call(hass, "memory_write", {"name": "x.md", "text": "x", "reason": "r"}, hass_read_only_user.id)
    assert "administrator" in reader.data["error"]

    ctx = llm.LLMContext(platform="mcp_server", context=None, language="en", assistant="conversation", device_id=None)
    prompt = (await llm.async_get_api(hass, LLM_API_ID, ctx)).api_prompt
    assert "- owner.md: Owner" in prompt and "Never store passwords" in prompt

    log = (await call(hass, "behavior_log", {"file": "owner.md"})).data["commits"]
    assert log[0]["reason"] == "they said so" and log[0]["files"] == ["A memory/owner.md"]
    gone = await call(hass, "memory_delete", {"name": "owner.md", "reason": "test"}, hass_admin_user.id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.sunrise_memory").state == "0"
    reader = await call(hass, "behavior_revert", {"commit": gone.data["commit"]}, hass_read_only_user.id)
    assert "administrator" in reader.data["error"]
    back = await call(hass, "behavior_revert", {"commit": gone.data["commit"]}, hass_admin_user.id)
    assert back.data["changed"] and back.data["files"] == ["A memory/owner.md"]
    await hass.async_block_till_done()
    assert hass.states.get("sensor.sunrise_memory").state == "1"
    bad = await call(hass, "behavior_revert", {"commit": "nope"}, hass_admin_user.id)
    assert bad.data["ok"] is False and "commit id" in bad.data["error"]
    skills = (await call(hass, "behavior_log", {"file": "build-a-skill"})).data["commits"]
    assert skills[-1]["author"] == "product"  # the built-in skills arrived as one commit


async def test_a_secret_goes_to_the_vault_when_the_house_has_one_and_stays_with_the_person_when_not(hass: HomeAssistant, hass_admin_user) -> None:
    from pytest_homeassistant_custom_component.common import MockConfigEntry, MockModule, mock_integration

    from homeassistant.config_entries import ConfigEntryState

    await setup_integration(hass)
    note = {"name": "house.md", "text": "# House\nThe alarm code: pin = 482915", "reason": "they told me"}

    async def refused() -> dict:
        res = await call(hass, "memory_write", dict(note), hass_admin_user.id)
        assert res.data["ok"] is False and res.data["secret"] == "a PIN" and "482915" not in str(res.data)
        return res.data

    alone = await refused()  # Sunrise by itself: nothing keeps keys, and the answer says what to do instead
    assert "stays with the person" in alone["error"] and "stays with them" in alone["next"] and "vault" not in str(alone)

    mock_integration(hass, MockModule("console", partial_manifest={"version": "0.40.0"}))
    MockConfigEntry(domain="console", state=ConfigEntryState.LOADED).add_to_hass(hass)
    assert "vault" not in str(await refused())  # a Console from before its vault

    mock_integration(hass, MockModule("console", partial_manifest={"version": "0.41.0"}))
    with_vault = await refused()
    assert "its vault" in with_vault["error"] and "vault tool, op=ask" in with_vault["next"] and "vault:<id>" in with_vault["next"]

    # The call log keeps what was asked, never the secret; and nothing was written.
    calls = (await call(hass, "log_run", {"op": "calls"}, hass_admin_user.id)).data["calls"]
    writes = [c for c in calls if c["tool"] == "memory_write"]
    assert len(writes) == 3 and "482915" not in str(writes) and all(c["args"]["text"] == "(not kept: it held a secret)" for c in writes)
    assert (await call(hass, "memory_list")).data["files"] == []
    # The same words reach someone who writes a note without these tools (Console's own editor calls the store).
    store = hass.config_entries.async_entries("sunrise")[0].runtime_data.store
    with pytest.raises(SecretRefused, match="its vault"):
        await hass.async_add_executor_job(lambda: store.memory_write("house.md", note["text"], reason="r"))
