from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.server import create_app


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(tmp_path / "d"))


def test_disclaimer_persists_across_restart(tmp_path: Path) -> None:
    c = TestClient(create_app(tmp_path))
    assert c.get("/api/settings/disclaimer").json() == {"accepted": False, "accepted_at": None}
    first = c.put("/api/settings/disclaimer").json()
    assert first["accepted"] and first["accepted_at"]
    again = c.put("/api/settings/disclaimer").json()
    assert again["accepted_at"] == first["accepted_at"]  # first acceptance kept
    restarted = TestClient(create_app(tmp_path))
    assert restarted.get("/api/settings/disclaimer").json() == first


def test_tax_profile_default_roundtrip_and_decimal(client: TestClient) -> None:
    assert client.get("/api/settings/tax-profile").json() == {
        "church_tax_rate": "0",
        "joint": False,
        "freistellungsauftrag_share": "1",
    }
    body = {"church_tax_rate": "0.09", "joint": True, "freistellungsauftrag_share": "0.5"}
    assert client.put("/api/settings/tax-profile", json=body).json() == body
    got = client.get("/api/settings/tax-profile").json()
    assert got == body
    assert Decimal(got["church_tax_rate"]) == Decimal("0.09")


@pytest.mark.parametrize(
    "body",
    [
        {"church_tax_rate": "0.05"},  # not an allowed KiSt rate
        {"freistellungsauftrag_share": "1.5"},
        {"freistellungsauftrag_share": "-0.1"},
        {"freistellungsauftrag_share": "0.123456"},
        {"joint": "maybe"},
    ],
)
def test_tax_profile_validation(client: TestClient, body: dict[str, object]) -> None:
    assert client.put("/api/settings/tax-profile", json=body).status_code == 422
    assert client.get("/api/settings/tax-profile").json()["church_tax_rate"] == "0"  # unchanged


def test_fee_profiles_examples_edit_and_add(client: TestClient) -> None:
    listed = client.get("/api/settings/fee-profiles").json()
    assert [p["id"] for p in listed] == ["neobroker", "direktbank", "filialbank"]
    assert all(p["is_example"] for p in listed)

    edit = {"name": "Neo", "flat": "0.99", "free_savings_plans": True}
    r = client.put("/api/settings/fee-profiles/neobroker", json=edit)
    assert r.status_code == 200 and r.json()["flat"] == "0.99" and r.json()["is_example"]

    new = {"name": " Mein Broker ", "flat": "1.5", "percent": "0.001", "minimum": "2",
           "maximum": "20"}  # fmt: skip
    r = client.put("/api/settings/fee-profiles/mein-broker", json=new)
    assert r.status_code == 200
    out = r.json()
    assert out["name"] == "Mein Broker" and not out["is_example"]
    assert Decimal(out["percent"]) == Decimal("0.001") and Decimal(out["maximum"]) == 20

    listed = {p["id"]: p for p in client.get("/api/settings/fee-profiles").json()}
    assert list(listed)[-1] == "mein-broker" and listed["neobroker"]["flat"] == "0.99"
    assert listed["direktbank"]["flat"] == "4.90"


@pytest.mark.parametrize(
    "pid,body",
    [
        ("x", {"name": ""}),
        ("x", {"name": "  "}),
        ("x", {"name": "a", "flat": "-1"}),
        ("x", {"name": "a", "percent": "1.5"}),
        ("x", {"name": "a", "minimum": "5", "maximum": "2"}),
        ("x", {"name": "a", "flat": "abc"}),
        ("Bad Id!", {"name": "a"}),
    ],
)
def test_fee_profile_validation(client: TestClient, pid: str, body: dict[str, object]) -> None:
    assert client.put(f"/api/settings/fee-profiles/{pid}", json=body).status_code == 422
    assert len(client.get("/api/settings/fee-profiles").json()) == 3


def test_storage_info(client: TestClient, tmp_path: Path) -> None:
    info = client.get("/api/settings/storage").json()
    assert info["data_dir"] == str(tmp_path / "d")
    assert info["portable"] is False and info["portable_flag"] == "portable.flag"


def test_theme_setting_defaults_validates_and_persists(tmp_path: Path) -> None:
    c = TestClient(create_app(tmp_path))
    assert c.get("/api/settings/theme").json() == {"theme": "system"}
    assert c.put("/api/settings/theme", json={"theme": "hc-dark"}).json() == {"theme": "hc-dark"}
    assert c.put("/api/settings/theme", json={"theme": "neon"}).status_code == 422
    assert TestClient(create_app(tmp_path)).get("/api/settings/theme").json() == {
        "theme": "hc-dark"
    }
