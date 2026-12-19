"""REST API: the same assistant as the Flask pages, for other programs (an app, a website, a bot).

    GET  /api/health                  is the API running?
    GET  /api/properties              slug and name of each property
    POST /api/properties/{slug}/ask   {"question": "..."} -> {"answer", "source", "in_guide"}

The answers come from the same code as the guest page (assistant/answer.py), the same
config.toml and documents (the data folder) and the same daily limit (limites.sqlite3).
Nothing here changes the Flask app. The API keeps no conversation: every question stands alone.

FastAPI writes the documentation by itself: open /docs once the API is running.

Run on this computer:  uvicorn api.asgi:app --port 8001   then open http://127.0.0.1:8001/docs
"""

import logging
import os
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from werkzeug.datastructures import LanguageAccept
from werkzeug.http import parse_accept_header

from app import (
    DEFAULT_GUEST_QUESTIONS_PER_HOUR,
    DEFAULT_QUESTIONS_PER_DAY,
    data_folder_setting,
    positive_number_setting,
)
from assistant import limits
from assistant.answer import answer_question
from assistant.documents import load_folder
from assistant.gemini_client import (
    DEFAULT_MAX_WAIT_SECONDS,
    FALLBACK_RESERVE_SECONDS,
    MIN_REQUEST_SECONDS,
    GeminiError,
    create_client,
    get_fallback_model_name,
    get_model_name,
)
from assistant.guest_messages import guest_message
from assistant.properties import Property, load_properties

logger = logging.getLogger("api")

MAX_QUESTION_CHARACTERS = 2000  # a longer question is refused (422) before any paid request

# HTTP code for each kind of GeminiError (see gemini_client.py):
# 503 Service Unavailable: busy, or not set up yet (no API key); trying later may work.
# 502 Bad Gateway: the AI service answered with an error or with nothing.
ERROR_STATUS = {"busy": 503, "not_set_up": 503, "failed": 502, "empty": 502}


# ---------- Pydantic models: the shape of the JSON that comes in and goes out ----------
# FastAPI checks every request against these classes. A request that does not fit
# (no "question", a number instead of text, an extra field) gets 422 with the reason,
# and the code below never runs. They also appear in /docs as examples.

class AskRequest(BaseModel):
    # strip spaces at both ends; refuse fields that are not listed here
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARACTERS,
                          examples=["What is the Wi-Fi password?"])


class AskResponse(BaseModel):
    answer: str = Field(description="The answer, in the language of the question.")
    source: list[str] = Field(description="The guide's documents the answer comes from (empty if none).")
    in_guide: bool = Field(description="False when the house guide does not have the answer.")


class PropertySummary(BaseModel):
    slug: str
    name: str


class Health(BaseModel):
    status: str


def browser_languages(request):
    """The Accept-Language header in the form guest_message() and limit_message() expect."""
    return parse_accept_header(request.headers.get("accept-language"), LanguageAccept)


def create_api(client=None, data_folder=None):
    """Create the FastAPI app.

    Like create_app() in app.py: the tests pass a fake Gemini `client` and a temporary
    `data_folder`; when `client` is None the real one is created on the first question.
    """
    guest_questions_per_hour = positive_number_setting("GUEST_QUESTIONS_PER_HOUR", DEFAULT_GUEST_QUESTIONS_PER_HOUR)
    questions_per_day = positive_number_setting("QUESTIONS_PER_DAY", DEFAULT_QUESTIONS_PER_DAY)
    max_wait_seconds = positive_number_setting("GEMINI_MAX_WAIT_SECONDS", DEFAULT_MAX_WAIT_SECONDS,
                                               minimum=FALLBACK_RESERVE_SECONDS + MIN_REQUEST_SECONDS)
    # Behind a proxy the caller's real IP address comes in a header (as in app.py)
    client_ip_header = os.environ.get("CLIENT_IP_HEADER", "").strip() or None

    data_folder = Path(data_folder) if data_folder else data_folder_setting()
    properties = load_properties(data_folder)  # stops here if config.toml has a mistake
    limits_file = data_folder / "limites.sqlite3"  # the same counters as the guest page
    state = {"client": client}

    api = FastAPI(
        title="Guest AI Assistant API",
        description="Answers guests' questions from a holiday rental's house guide, "
                    "in the guest's language, and says which document the answer comes from.",
        version="1.0.0",
    )

    # ---------- Dependencies ----------
    # A dependency is a function FastAPI runs before a route, because the route asks for it
    # with Depends(...). Its result becomes an argument of the route. One check written once
    # (here: "does this property exist?") serves every route that needs it.

    def get_property(slug: str) -> Property:
        """The property for {slug} in the address, or 404 Not Found."""
        if slug not in properties:
            raise HTTPException(status_code=404, detail=f"There is no property {slug!r}.")
        return properties[slug]

    def get_client():
        """The Gemini client: the one passed in (fake in the tests) or the real one, made once."""
        if state["client"] is None:
            state["client"] = create_client()  # raises GeminiError("not_set_up") without a key
        return state["client"]

    def caller_address(request: Request) -> str:
        if client_ip_header:
            value = request.headers.get(client_ip_header, "").strip()
            if value:
                return value
        return request.client.host if request.client else "unknown"

    # ---------- Routes ----------
    # @api.get / @api.post tie an address and an HTTP method to a function.
    # response_model: FastAPI turns the returned value into that JSON shape (and shows it in /docs).

    @api.get("/api/health", response_model=Health)
    def health():
        """Answers at once, without calling Gemini: for checking that the API is up."""
        return {"status": "ok"}

    @api.get("/api/properties", response_model=list[PropertySummary])
    def list_properties():
        return [{"slug": prop.slug, "name": prop.name} for prop in properties.values()]

    @api.post("/api/properties/{slug}/ask", response_model=AskResponse,
              responses={404: {"description": "Unknown property"},
                         429: {"description": "Hourly or daily question limit reached"},
                         502: {"description": "The AI service could not answer"},
                         503: {"description": "The AI service is busy or not set up"}})
    def ask(body: AskRequest, request: Request, prop: Property = Depends(get_property)):
        # By the time this runs, FastAPI has already checked the JSON (body) and the slug (prop).
        languages = browser_languages(request)

        # Limits before the paid API call, in the same order as the guest page.
        # Each caller (IP address) has the hourly limit; everyone shares the daily one.
        if not limits.try_use(limits_file, f"api:{caller_address(request)}", guest_questions_per_hour, limits.HOUR):
            logger.warning("An API caller reached the hourly question limit.")  # never the question text
            raise HTTPException(status_code=429, detail=limits.limit_message("guest", languages))
        if not limits.try_use(limits_file, "all-questions", questions_per_day, limits.DAY):
            logger.warning("The daily question limit was reached.")
            raise HTTPException(status_code=429, detail=limits.limit_message("day", languages))

        try:
            answer = answer_question(get_client(), get_model_name(), load_folder(prop.documents_folder),
                                     body.question, business_name=prop.name,
                                     not_found_message=prop.not_found_message,
                                     fallback_model=get_fallback_model_name(),
                                     max_wait_seconds=max_wait_seconds)
        except GeminiError as error:
            logger.warning("No answer for an API caller: %s", error)
            raise HTTPException(status_code=ERROR_STATUS.get(error.kind, 502),
                                detail=guest_message(error.kind, languages))

        return AskResponse(answer=answer.text, source=answer.sources, in_guide=answer.found)

    return api
