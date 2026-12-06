"""The fake cloud itself behaves as the tests assume."""

from tests.fake_cloud import AUTHORIZE_PATH


async def test_api_needs_token(cloud, session, state):
    async with session.get(cloud.make_url("/api/devices")) as resp:
        assert resp.status == 401
    assert ("GET", "/api/devices") in state.calls


async def test_authorize_page_has_settings_and_cookie(cloud, session):
    async with session.get(
        cloud.make_url(AUTHORIZE_PATH), params={"code_challenge": "x"}
    ) as resp:
        text = await resp.text()
    assert "var SETTINGS = " in text
    assert any(c.key == "x-ms-cpim-trans" for c in session.cookie_jar)
