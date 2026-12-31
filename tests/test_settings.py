def test_preferences_backup_and_password_update(auth_client, test_user):
    pref_default = auth_client.get("/usuarios/preferencias")
    assert pref_default.status_code == 200
    assert pref_default.json()["moneda"] == "COP"
    assert pref_default.json()["dia_corte"] == 1
    assert pref_default.json()["zona_horaria"] == "America/Bogota"
    assert pref_default.json()["zona_horaria_guardada"] is False

    bad_tz = auth_client.put(
        "/usuarios/preferencias",
        json={"zona_horaria": "Invalid/Not_A_Zone"},
    )
    assert bad_tz.status_code == 422

    updated = auth_client.put(
        "/usuarios/preferencias",
        json={
            "moneda": "USD",
            "formato_numerico": "en-US",
            "dia_corte": 15,
            "idioma": "en",
            "zona_horaria": "America/Mexico_City",
        },
    )
    assert updated.status_code == 200
    assert updated.json()["moneda"] == "USD"
    assert updated.json()["dia_corte"] == 15
    assert updated.json()["idioma"] == "en"
    assert updated.json()["zona_horaria"] == "America/Mexico_City"
    assert updated.json()["zona_horaria_guardada"] is True

    backup = auth_client.get("/usuarios/backup")
    assert backup.status_code == 200
    b = backup.json()
    assert b["preferencias"]["zona_horaria"] == "America/Mexico_City"
    assert "cuentas" in b
    assert "categorias" in b
    assert "movimientos" in b
    assert "transferencias" in b
    assert "compromisos" in b
    assert "preferencias" in b
    assert "password" not in str(b["usuario"])

    # Wrong current password fails 400
    bad_pw = auth_client.put(
        "/usuarios/password",
        json={"password_actual": "WrongPass!", "password_nueva": "NewValidPass123!"},
    )
    assert bad_pw.status_code == 400

    ok_pw = auth_client.put(
        "/usuarios/password",
        json={"password_actual": "TestPass123!", "password_nueva": "NewValidPass123!"},
    )
    assert ok_pw.status_code == 200
