"""Tests for the REST API (api/main.py), with FastAPI's TestClient and the fake Gemini client.

TestClient sends requests to the API inside the test, without starting a server, and gives
back the response: status code, headers and JSON. No test calls the real Gemini API.
"""

import logging

import pytest
from fastapi.testclient import TestClient

from api.main import MAX_QUESTION_CHARACTERS, create_api
from app import create_app
from conftest import GUEST, SLUG
from helpers import FakeGeminiClient, api_error

ASK = f"/api/properties/{SLUG}/ask"
WIFI_REPLY = "The Wi-Fi password is azulejo2026.\nSOURCE: the-house.md"
NOT_IN_GUIDE_REPLY = "That is not in the house guide. Please message the host on Airbnb.\nSOURCE: none"


def make_api(data_folder, *replies):
    """A TestClient for an API whose Gemini client is fake. Returns (client, fake Gemini)."""
    gemini = FakeGeminiClient(*replies)
    return TestClient(create_api(client=gemini, data_folder=data_folder)), gemini


# ---------- Health and properties ----------

def test_health_answers_ok_without_calling_gemini(data_folder):
    client, gemini = make_api(data_folder)
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert gemini.models.calls == []


def test_properties_lists_slug_and_name(data_folder):
    client, _ = make_api(data_folder)
    response = client.get("/api/properties")
    assert response.status_code == 200
    assert response.json() == [{"slug": SLUG, "name": "Casa Test Example"}]


def test_properties_lists_every_property_in_config_order(data_folder):
    second = data_folder / "alojamentos" / "casa-lisboa-x1" / "documentos"
    second.mkdir(parents=True)
    with open(data_folder / "config.toml", "a", encoding="utf-8") as config:
        config.write('\n[[property]]\nslug = "casa-lisboa-x1"\nname = "Casa Lisboa Example"\n')
    client, _ = make_api(data_folder)
    assert [prop["slug"] for prop in client.get("/api/properties").json()] == [SLUG, "casa-lisboa-x1"]


# ---------- Asking ----------

def test_ask_returns_answer_source_and_in_guide(data_folder):
    client, _ = make_api(data_folder, WIFI_REPLY)
    response = client.post(ASK, json={"question": "What is the Wi-Fi password?"})
    assert response.status_code == 200
    assert response.json() == {
        "answer": "The Wi-Fi password is azulejo2026.",
        "source": ["the-house.md"],
        "in_guide": True,
    }


def test_api_keeps_no_history_every_question_stands_alone(data_folder):
    client, gemini = make_api(data_folder, WIFI_REPLY, WIFI_REPLY)
    client.post(ASK, json={"question": "What is the Wi-Fi password?"})
    client.post(ASK, json={"question": "And the address?"})
    second = gemini.models.calls[1]["contents"]
    assert "<history>" not in second and "What is the Wi-Fi password?" not in second


def test_ask_sends_the_question_and_the_whole_guide_to_gemini(data_folder):
    client, gemini = make_api(data_folder, WIFI_REPLY)
    client.post(ASK, json={"question": "  What is the Wi-Fi password?  "})
    prompt = gemini.models.calls[0]["contents"]
    assert "What is the Wi-Fi password?" in prompt
    assert '<document name="the-house.md">' in prompt
    assert '<document name="house-rules.md">' in prompt
    assert "Casa Test Example" in prompt                       # the property's name
    assert "Please message the host on Airbnb." in prompt     # its not-found message


def test_answer_not_in_guide_has_no_source(data_folder):
    client, _ = make_api(data_folder, NOT_IN_GUIDE_REPLY)
    response = client.post(ASK, json={"question": "Do you have a baby cot?"})
    assert response.status_code == 200
    assert response.json() == {
        "answer": "That is not in the house guide. Please message the host on Airbnb.",
        "source": [],
        "in_guide": False,
    }


def test_made_up_source_names_are_left_out(data_folder):
    client, _ = make_api(data_folder, "Quiet hours start at 22:00.\nSOURCE: house-rules.md, secret.md")
    assert client.post(ASK, json={"question": "Quiet hours?"}).json()["source"] == ["house-rules.md"]


def test_response_has_no_language_field(data_folder):
    client, _ = make_api(data_folder, WIFI_REPLY)
    assert "language" not in client.post(ASK, json={"question": "Wi-Fi?"}).json()


def test_a_document_added_after_start_is_used(data_folder, documents_folder):
    client, gemini = make_api(data_folder, WIFI_REPLY)
    (documents_folder / "parking.md").write_text("Parking costs 10 euros a day.", encoding="utf-8")
    client.post(ASK, json={"question": "Parking?"})
    assert '<document name="parking.md">' in gemini.models.calls[0]["contents"]


# ---------- 404: unknown property ----------

def test_unknown_slug_is_404_and_gemini_is_not_called(data_folder):
    client, gemini = make_api(data_folder)
    response = client.post("/api/properties/no-such-place/ask", json={"question": "Wi-Fi?"})
    assert response.status_code == 404
    assert "no-such-place" in response.json()["detail"]
    assert gemini.models.calls == []


# ---------- 422: invalid request ----------

@pytest.mark.parametrize("body", [
    {},                                                   # no question
    {"question": ""},                                     # empty
    {"question": "    "},                                 # only spaces
    {"question": 42},                                     # not text
    {"question": "x" * (MAX_QUESTION_CHARACTERS + 1)},    # too long
    {"question": "Wi-Fi?", "language": "en"},             # a field the API does not know
])
def test_invalid_request_is_422_and_gemini_is_not_called(data_folder, body):
    client, gemini = make_api(data_folder)
    response = client.post(ASK, json=body)
    assert response.status_code == 422
    assert gemini.models.calls == []


def test_body_that_is_not_json_is_422(data_folder):
    client, _ = make_api(data_folder)
    response = client.post(ASK, content="question=Wi-Fi", headers={"content-type": "text/plain"})
    assert response.status_code == 422


def test_invalid_request_does_not_use_up_the_daily_limit(data_folder, monkeypatch, pinned_limits_clock):
    monkeypatch.setenv("QUESTIONS_PER_DAY", "1")
    client, _ = make_api(data_folder, WIFI_REPLY)
    client.post(ASK, json={"question": ""})
    assert client.post(ASK, json={"question": "Wi-Fi?"}).status_code == 200


def test_longest_allowed_question_is_accepted(data_folder):
    client, _ = make_api(data_folder, WIFI_REPLY)
    assert client.post(ASK, json={"question": "x" * MAX_QUESTION_CHARACTERS}).status_code == 200


# ---------- 429: limits ----------

def test_daily_limit_is_429_and_gemini_is_not_called(data_folder, monkeypatch, pinned_limits_clock):
    monkeypatch.setenv("QUESTIONS_PER_DAY", "2")
    client, gemini = make_api(data_folder, WIFI_REPLY, WIFI_REPLY)
    assert client.post(ASK, json={"question": "Wi-Fi?"}).status_code == 200
    assert client.post(ASK, json={"question": "Wi-Fi?"}).status_code == 200
    response = client.post(ASK, json={"question": "Wi-Fi?"})
    assert response.status_code == 429
    assert "limit of questions for today" in response.json()["detail"]
    assert len(gemini.models.calls) == 2


def test_limit_message_is_in_the_callers_language(data_folder, monkeypatch, pinned_limits_clock):
    monkeypatch.setenv("QUESTIONS_PER_DAY", "1")
    client, _ = make_api(data_folder, WIFI_REPLY)
    client.post(ASK, json={"question": "Wi-Fi?"})
    response = client.post(ASK, json={"question": "Wi-Fi?"}, headers={"accept-language": "pt-PT,pt;q=0.9"})
    assert response.status_code == 429
    assert response.json()["detail"].startswith("O assistente atingiu o limite de perguntas")


def test_the_daily_limit_is_shared_with_the_guest_page(data_folder, monkeypatch, pinned_limits_clock):
    """The API and the Flask page count in the same limites.sqlite3: one daily total."""
    monkeypatch.setenv("QUESTIONS_PER_DAY", "1")
    flask_client = create_app(client=FakeGeminiClient(WIFI_REPLY), data_folder=data_folder).test_client()
    flask_client.get(GUEST)
    flask_client.post(f"{GUEST}/ask", data={"question": "Wi-Fi?"})

    client, gemini = make_api(data_folder)
    assert client.post(ASK, json={"question": "Wi-Fi?"}).status_code == 429
    assert gemini.models.calls == []


def test_hourly_limit_per_caller_is_429(data_folder, monkeypatch, pinned_limits_clock):
    monkeypatch.setenv("GUEST_QUESTIONS_PER_HOUR", "1")
    client, _ = make_api(data_folder, WIFI_REPLY)
    assert client.post(ASK, json={"question": "Wi-Fi?"}).status_code == 200
    response = client.post(ASK, json={"question": "Wi-Fi?"})
    assert response.status_code == 429
    assert "in the last hour" in response.json()["detail"]


def test_hourly_limit_counts_each_address_apart(data_folder, monkeypatch, pinned_limits_clock):
    monkeypatch.setenv("GUEST_QUESTIONS_PER_HOUR", "1")
    monkeypatch.setenv("CLIENT_IP_HEADER", "X-Real-IP")
    client, _ = make_api(data_folder, WIFI_REPLY, WIFI_REPLY)
    assert client.post(ASK, json={"question": "Wi-Fi?"}, headers={"X-Real-IP": "203.0.113.1"}).status_code == 200
    assert client.post(ASK, json={"question": "Wi-Fi?"}, headers={"X-Real-IP": "203.0.113.2"}).status_code == 200
    assert client.post(ASK, json={"question": "Wi-Fi?"}, headers={"X-Real-IP": "203.0.113.1"}).status_code == 429


# ---------- Errors from Gemini ----------

def test_permanent_api_error_is_502(data_folder):
    client, gemini = make_api(data_folder, api_error(400))
    response = client.post(ASK, json={"question": "Wi-Fi?"})
    assert response.status_code == 502
    assert response.json()["detail"].startswith("The assistant could not answer")
    assert len(gemini.models.calls) == 1  # a permanent error is not tried again


def test_busy_service_is_503_after_new_attempts(data_folder):
    client, gemini = make_api(data_folder, *[api_error(503)] * 10)
    response = client.post(ASK, json={"question": "Wi-Fi?"})
    assert response.status_code == 503
    assert response.json()["detail"].startswith("The assistant is busy")
    assert len(gemini.models.calls) > 1  # temporary errors are tried again


def test_temporary_error_then_answer_is_200(data_folder):
    client, _ = make_api(data_folder, api_error(503), WIFI_REPLY)
    assert client.post(ASK, json={"question": "Wi-Fi?"}).status_code == 200


def test_missing_api_key_is_503(data_folder):
    # client=None: the API would create the real client, but conftest removed GEMINI_API_KEY
    client = TestClient(create_api(data_folder=data_folder))
    response = client.post(ASK, json={"question": "Wi-Fi?"})
    assert response.status_code == 503
    assert response.json()["detail"] == "The assistant is not set up yet. Please contact your host."


def test_error_message_is_in_the_callers_language(data_folder):
    client, _ = make_api(data_folder, api_error(400))
    response = client.post(ASK, json={"question": "Wi-Fi?"}, headers={"accept-language": "es"})
    assert response.json()["detail"].startswith("El asistente no ha podido responder")


# ---------- Privacy ----------

def test_question_text_never_reaches_the_logs(data_folder, monkeypatch, caplog):
    monkeypatch.setenv("QUESTIONS_PER_DAY", "1")
    client, _ = make_api(data_folder, api_error(400))
    with caplog.at_level(logging.DEBUG):
        client.post(ASK, json={"question": "My passport is X1234567"})   # an error: logged
        client.post(ASK, json={"question": "My passport is X1234567"})   # the limit: logged
    assert caplog.records                     # something was logged...
    assert "X1234567" not in caplog.text      # ...but never the question


# ---------- Automatic documentation ----------

def test_docs_page_and_openapi_schema_are_served(data_folder):
    client, _ = make_api(data_folder)
    assert client.get("/docs").status_code == 200
    schema = client.get("/openapi.json").json()
    assert set(schema["paths"]) == {"/api/health", "/api/properties", "/api/properties/{slug}/ask"}
    assert set(schema["components"]["schemas"]["AskResponse"]["properties"]) == {"answer", "source", "in_guide"}
