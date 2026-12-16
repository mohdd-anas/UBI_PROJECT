

def test_production_forces_secure_session_cookies(demo_world, new_client, settings_override):
    from tests.conftest import TEST_PASSWORD

    settings_override(app_env="production", cookie_secure=False)
    r = new_client().post("/api/auth/login", json={"email": "asha@ledgerline.demo", "password": TEST_PASSWORD})
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie
    settings_override(app_env="development")
    r = new_client().post("/api/auth/login", json={"email": "asha@ledgerline.demo", "password": TEST_PASSWORD})
    assert "secure" not in r.headers["set-cookie"].lower()
