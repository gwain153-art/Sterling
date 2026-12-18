"""His iPhone's reminders, synced into a Home Assistant to-do list: Sterling can read them, and nothing else."""
import httpx
import pytest

from sterling.actions import Actions
from sterling.brain import tools_for
from sterling.home import FakeHome, HomeAssistant, HomeError
from sterling.memory import Memory
from helpers import settings

ITEMS = [{"summary": "Cancel Apple Arcade (EE free trial ends ~28 Jan)", "uid": "1", "status": "needs_action"},
         {"summary": "Haircut", "uid": "2", "status": "needs_action", "due": "2026-12-20"}]


def names(room): return [t["name"] for t in tools_for(room)]


@pytest.mark.asyncio
async def test_reads_the_synced_list():
    s = settings(ha_url="http://ha", ha_token="x")
    asked = []
    def handler(req):
        asked.append((req.method, req.url.path, req.content))
        if req.url.path == "/api/states":
            return httpx.Response(200, json=[{"entity_id": "todo.shopping_list", "state": "2", "attributes": {}}])
        if req.url.path == "/api/services/todo/get_items":
            return httpx.Response(200, json={"service_response": {"todo.shopping_list": {"items": ITEMS}}})
        return httpx.Response(200, text="[]")
    h = HomeAssistant(s, httpx.AsyncClient(base_url="http://ha", transport=httpx.MockTransport(handler)))
    await h.refresh()
    assert h.room.todo_entity == "todo.shopping_list" and "iphone_reminders" in names(h.room)
    r = await Actions(h, Memory(":memory:"), s).iphone_reminders()
    assert r.ok and "~28 Jan" in r.reply and "Haircut (due 2026-12-20)" in r.reply and not r.changed
    assert b"needs_action" in asked[-1][2]


@pytest.mark.asyncio
async def test_not_offered_without_a_list_and_failures_are_plain():
    s = settings()
    home = FakeHome(s)
    a = Actions(home, Memory(":memory:"), s)
    assert "iphone_reminders" not in names(home.room) and not (await a.iphone_reminders()).ok
    home.room.todo_entity = "todo.x"
    async def down(): raise HomeError("down")
    home.todo = down
    assert "couldn't read" in (await a.iphone_reminders()).reply
    async def none(): return []
    home.todo = none
    assert (await a.iphone_reminders()).reply == "No open iPhone reminders."
